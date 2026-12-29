"""Synthetic libraries, isolated SQLite and mocked provider transport only."""
import asyncio
from contextlib import contextmanager,nullcontext
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock,MagicMock,patch

from django.core.cache import cache
from django.test import SimpleTestCase,RequestFactory,override_settings
from sqlalchemy import create_engine,text
from sqlalchemy.orm import Session

from app.lfg.lfg_api_auth import APIPrincipal,APIAuthError
from .auth import CORVUS_READ_SCOPE
from .build_analysis import BuildAnalysisError
from . import steamquest,igdb_discovery as igdb,discovery_api


CACHE={'default':{'BACKEND':'django.core.cache.backends.locmem.LocMemCache','LOCATION':'discovery-tests'}}


@override_settings(CACHES=CACHE)
class SteamQuestAPITests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.engine=create_engine('sqlite://');self.addCleanup(self.engine.dispose)
        with self.engine.begin() as db:
            db.execute(text('CREATE TABLE web_users (id INTEGER,steam_id TEXT,is_banned INTEGER,is_disabled INTEGER,share_steam_library INTEGER)'))
            db.execute(text("INSERT INTO web_users VALUES (1,'10000000000000001',0,0,0),(2,'10000000000000002',0,0,0),(3,NULL,0,0,0),(4,'10000000000000004',1,0,0)"))
        @contextmanager
        def session():
            with Session(self.engine) as db:yield db
        self.session=session
        self.addCleanup(patch.stopall)
        patch('app.corvus_gateway.steamquest.get_db_session',session).start()
        patch('app.corvus_gateway.steam_activity._owner_lock',lambda _:nullcontext()).start()
        self.games=patch('app.questlog_web.steam_auth.get_steam_owned_games').start()
        self.games.return_value=[{'app_id':10,'name':'Owned A','playtime_minutes':0},
                                 {'app_id':20,'name':'Owned B','playtime_minutes':30}]

    def test_picks_only_authenticated_owners_library_without_public_sharing(self):
        value=steamquest.pick(1,{})
        self.assertIn(value['game']['steam_app_id'],{10,20})
        self.assertEqual(self.games.call_args.args[0],'10000000000000001')
        self.assertEqual(value['eligible_count'],2)
        self.assertFalse(value['library_contents_returned'])
        self.assertNotIn('10000000000000001',json.dumps(value))

    def test_cross_owner_cache_isolation(self):
        steamquest.pick(1,{})
        self.games.return_value=[{'app_id':30,'name':'Other owners game','playtime_minutes':1}]
        value=steamquest.pick(2,{})
        self.assertEqual(value['game']['steam_app_id'],30)
        self.assertEqual(self.games.call_count,2)

    def test_unplayed_exclusion_and_playtime_filters(self):
        value=steamquest.pick(1,{'unplayed_only':True})
        self.assertEqual(value['game']['steam_app_id'],10)
        value=steamquest.pick(1,{'min_playtime_minutes':10,'max_playtime_minutes':50})
        self.assertEqual(value['game']['steam_app_id'],20)
        with self.assertRaises(BuildAnalysisError) as error:
            steamquest.pick(1,{'exclude_app_ids':[10,20]})
        self.assertEqual(error.exception.code,'steam_no_matching_games')
        self.assertEqual(self.games.call_count,1)

    def test_unlinked_banned_and_missing_account_never_fetch(self):
        for owner,status in [(3,409),(4,403),(999,403)]:
            with self.subTest(owner=owner),self.assertRaises(BuildAnalysisError) as error:steamquest.pick(owner,{})
            self.assertEqual(error.exception.status,status)
        self.games.assert_not_called()

    def test_no_owner_steam_or_scope_overrides_or_invalid_filter_types(self):
        for payload in ({'steam_id':'10000000000000002'},{'owner':2},{'user_id':2},
                        {'unplayed_only':'true'},{'exclude_app_ids':[True]},
                        {'min_playtime_minutes':20,'max_playtime_minutes':1}):
            with self.subTest(payload=payload),self.assertRaises(BuildAnalysisError):steamquest.pick(1,payload)
        self.games.assert_not_called()

    def test_privacy_error_and_upstream_failure_are_distinct(self):
        from app.questlog_web.steam_auth import SteamAPIError
        for kind,status in [('library_private',403),('request_failed',503),('not_configured',503)]:
            self.games.side_effect=SteamAPIError(kind)
            with self.subTest(kind=kind),self.assertRaises(BuildAnalysisError) as error:steamquest.pick(1,{})
            self.assertEqual(error.exception.status,status)
            self.assertEqual(error.exception.code,'steam_'+kind)

    def test_unlink_during_fetch_prevents_data_return(self):
        games=self.games.return_value
        def unlink(*args,**kwargs):
            with self.engine.begin() as db:db.execute(text('UPDATE web_users SET steam_id=NULL WHERE id=1'))
            return games
        self.games.side_effect=unlink
        with self.assertRaises(BuildAnalysisError):steamquest.pick(1,{})

    def test_empty_library_is_not_called_private(self):
        self.games.return_value=[]
        with self.assertRaises(BuildAnalysisError) as error:steamquest.pick(1,{})
        self.assertEqual(error.exception.code,'steam_no_matching_games')

    def test_expired_library_is_not_used_after_privacy_change(self):
        from app.questlog_web.steam_auth import SteamAPIError
        with patch('app.corvus_gateway.steamquest.time.time',return_value=1000):steamquest.pick(1,{})
        self.games.side_effect=SteamAPIError('library_private')
        with patch('app.corvus_gateway.steamquest.time.time',return_value=1061):
            with self.assertRaises(BuildAnalysisError) as error:steamquest.pick(1,{})
        self.assertEqual(error.exception.code,'steam_library_private')
        self.assertEqual(self.games.call_count,2)


@override_settings(CACHES=CACHE)
class IGDBDiscoveryTests(SimpleTestCase):
    def setUp(self):cache.clear()

    def test_query_covers_catalog_and_uses_current_igdb_field_names(self):
        endpoint,body,limit,offset=igdb.query_spec('games',{'q':'Elden Ring','genres':'12','platforms':'6'})
        self.assertEqual(endpoint,'games');self.assertEqual(limit,25)
        self.assertIn('search "Elden Ring";',body)
        self.assertIn('game_type.type',body);self.assertIn('game_status.status',body)
        self.assertIn('genres = (12)',body);self.assertIn('platforms = (6)',body)
        self.assertNotIn('version_parent = null',body)
        self.assertNotIn('game_type.name',body)

    def test_query_injection_remains_a_quoted_string(self):
        _,body,_,_=igdb.query_spec('games',{'q':'name"; limit 500; \\other'})
        self.assertIn('name\\"; limit 500;',body)
        self.assertTrue(body.endswith('limit 26; offset 0;'))

    def test_upcoming_undated_paging_and_sorted_text_search(self):
        _,body,_,offset=igdb.query_spec('upcoming',{'limit':'50','offset':'50'},now=1000)
        self.assertIn('first_release_date >= 1000',body)
        self.assertIn('sort first_release_date asc',body);self.assertEqual(offset,50)
        _,body,_,_=igdb.query_spec('games',{'release':'undated'})
        self.assertIn('first_release_date = null',body)
        _,body,_,_=igdb.query_spec('games',{'q':'survival','match':'text','sort':'rating'})
        self.assertIn('summary ~ *"survival"*',body);self.assertIn('sort total_rating desc',body)

    def test_reference_migration_status_and_type_are_not_names(self):
        for kind,label in [('game-types','type'),('game-statuses','status')]:
            _,body,_,_=igdb.query_spec('reference',{},reference=kind)
            self.assertIn('fields '+label+';',body)
            self.assertIn('sort '+label+' asc;',body)

    def test_unknown_fields_raw_queries_owners_and_invalid_ids_rejected(self):
        for params in ({'where':'id>0'},{'fields':'*'},{'url':'http://localhost'},
            {'owner_user_id':'2'},{'limit':'51'},{'genres':'12);limit 500'},{'offset':'²'},
            {'sort':'raw_sql'},{'q':'x'},{'q':'Name','sort':'rating'}):
            with self.subTest(params=params),self.assertRaises(BuildAnalysisError):igdb.query_spec('games',params)

    @patch('app.corvus_gateway.igdb_discovery._catalog_lock',return_value=nullcontext())
    @patch('app.corvus_gateway.igdb_discovery._fetch',new_callable=AsyncMock)
    def test_provider_pagination_cache_and_links(self,fetch,lock):
        fetch.return_value=[{'id':1,'name':'One','slug':'one'},{'id':2,'name':'Two','slug':'two'}]
        first=igdb.catalog('games',{'limit':'1'})
        second=igdb.catalog('games',{'limit':'1'})
        self.assertTrue(first['has_more']);self.assertEqual(first['next_offset'],1)
        self.assertEqual(first['results'][0]['igdb_url'],'https://www.igdb.com/games/one')
        self.assertEqual(first,second);self.assertEqual(fetch.await_count,1)

    @patch('app.corvus_gateway.igdb_discovery._catalog_lock',return_value=nullcontext())
    @patch('app.corvus_gateway.igdb_discovery._fetch',new_callable=AsyncMock)
    def test_upstream_failure_is_not_empty_or_local_fallback(self,fetch,lock):
        fetch.side_effect=TimeoutError()
        with self.assertRaises(BuildAnalysisError) as error:igdb.catalog('games',{'q':'Missing'})
        self.assertEqual(error.exception.code,'igdb_unavailable')

    def test_external_steam_ids_must_match_trusted_app_url(self):
        row=igdb._record({'id':1,'name':'One','slug':'one','authorization':'example-not-forwarded',
            'external_games':[{'uid':'10','url':'https://store.steampowered.com/app/10/'},
                {'uid':'20','url':'https://evil.invalid/steampowered.com/app/20/'},
                {'uid':'30','url':'https://store.steampowered.com/app/40/'}]})
        self.assertEqual(row['steam_app_ids'],[10]);self.assertNotIn('authorization',row)


@override_settings(CACHES=CACHE)
class DiscoveryIngressTests(SimpleTestCase):
    def setUp(self):
        cache.clear();self.factory=RequestFactory()
        self.principal=APIPrincipal('example',SimpleNamespace(id=1),frozenset({CORVUS_READ_SCOPE}),'example',True)

    @patch('app.corvus_gateway.auth.resolve_api_principal')
    @patch('app.corvus_gateway.steamquest.pick',return_value={'schema':'example','game':{'name':'Owned'}})
    def test_post_uses_read_authority_and_final_revoke_blocks_result(self,pick,resolve):
        resolve.return_value=self.principal
        response=discovery_api.steam_pick(self.factory.post('/',data='{}',content_type='application/json'))
        self.assertEqual(response.status_code,200)
        self.assertEqual(pick.call_args.args,(1,{}))
        self.assertEqual(response['Cache-Control'],'no-store')
        resolve.side_effect=[self.principal,APIAuthError('invalid_token','Invalid',401)]
        response=discovery_api.steam_pick(self.factory.post('/',data='{}',content_type='application/json'))
        self.assertEqual(response.status_code,401)
        self.assertNotIn('Owned',response.content.decode())

    @patch('app.corvus_gateway.auth.resolve_api_principal')
    def test_pick_get_delete_and_actor_override_rejected(self,resolve):
        for method in ('get','delete'):
            response=discovery_api.steam_pick(getattr(self.factory,method)('/'))
            self.assertEqual(response.status_code,405)
        resolve.assert_not_called()
        response=discovery_api.steam_pick(self.factory.post('/',HTTP_X_QUESTLOG_ACTOR_USER='2'))
        self.assertEqual(response.status_code,403)

    @patch('app.corvus_gateway.auth.resolve_api_principal')
    @patch('app.corvus_gateway.igdb_discovery.catalog')
    def test_duplicate_query_and_random_account_selectors_are_rejected(self,catalog,resolve):
        resolve.return_value=self.principal
        response=discovery_api.endpoint(self.factory.get('/?q=a&q=b'),'games')
        self.assertEqual(response.status_code,400)
        catalog.assert_not_called()
        response=discovery_api.steam_pick(self.factory.post('/',data='{"owner_user_id":2}',content_type='application/json'))
        self.assertEqual(response.status_code,400)

    def test_routes_and_both_openapi_audiences_are_explicit(self):
        from django.urls import resolve
        from .openapi_game_data import document as core
        from app.alfador_tracker.openapi_game_data import document as native
        pick='/api/v1/corvus/me/steamquest/pick/'
        self.assertEqual(resolve(pick).func,discovery_api.steam_pick)
        self.assertIn(pick,core()['paths'])
        self.assertNotIn('/api/v1/alfador-tracker/me/steamquest/pick/',native()['paths'])
        self.assertIn('/api/v1/alfador-tracker/discovery/games/',native()['paths'])


class IGDBTransportTests(SimpleTestCase):
    def test_fixed_worker_private_pipe_environment_and_hard_timeout(self):
        client=SimpleNamespace(client_id='example-client',client_secret='example-not-live')
        result=SimpleNamespace(returncode=0,stdout=b'{"rows":[{"id":1,"name":"One"}]}')
        with patch('app.utils.igdb._client',client),patch('app.corvus_gateway.igdb_discovery.subprocess.run',return_value=result) as runner:
            result=asyncio.run(igdb._fetch('games','fields name; limit 1;'))
        self.assertEqual(result,[{'id':1,'name':'One'}])
        args=runner.call_args.args[0];options=runner.call_args.kwargs
        self.assertEqual(args[1],'-I');self.assertTrue(args[2].endswith('/igdb_worker.py'))
        self.assertNotIn(client.client_secret,str(args))
        self.assertNotIn(client.client_secret,str(options['env']))
        self.assertEqual(options['timeout'],10)
        self.assertEqual(json.loads(options['input'])['endpoint'],'games')

    def test_hard_timeout_is_safe_and_bounded(self):
        import subprocess
        client=SimpleNamespace(client_id='example-client',client_secret='example-not-live')
        with patch('app.utils.igdb._client',client),patch('app.corvus_gateway.igdb_discovery.subprocess.run',side_effect=subprocess.TimeoutExpired('fixed-worker',10)):
            with self.assertRaises(BuildAnalysisError) as error:asyncio.run(igdb._fetch('games','fields name;'))
        self.assertEqual(error.exception.code,'igdb_unavailable')

    def test_worker_fixed_origins_no_redirects_and_no_proxy(self):
        from . import igdb_worker
        auth=MagicMock();auth.__enter__.return_value=auth;auth.status_code=200
        auth.iter_content.return_value=[b'{"access_token":"example-not-live"}']
        record=MagicMock();record.__enter__.return_value=record;record.status_code=200
        record.iter_content.return_value=[b'[{"id":1,"name":"One"}]']
        session=MagicMock();session.__enter__.return_value=session
        session.post.side_effect=[auth,record]
        with patch.object(igdb_worker.requests,'Session',return_value=session):
            result=igdb_worker.fetch({'client_id':'example','client_secret':'example-not-live','endpoint':'games','query':'fields name;'})
        self.assertEqual(result,{'rows':[{'id':1,'name':'One'}]})
        self.assertFalse(session.trust_env)
        calls=session.post.call_args_list
        self.assertEqual(calls[0].args[0],'https://id.twitch.tv/oauth2/token')
        self.assertEqual(calls[1].args[0],'https://api.igdb.com/v4/games')
        self.assertTrue(all(call.kwargs['allow_redirects'] is False for call in calls))


class SteamBoundedTransportTests(SimpleTestCase):
    @patch("app.utils.steam_quota.reserve", new=lambda: None)
    def test_bounded_transport_preserves_response_and_does_not_pass_secrets_in_argv(self):
        from app.utils.secure_http import steam_owned_games_get
        result=SimpleNamespace(returncode=0,stdout=b'{"status":200,"body":"{\\"response\\":{\\"games\\":[]}}"}')
        with patch('app.utils.secure_http.subprocess.run',return_value=result) as runner:
            response=steam_owned_games_get('example-not-live',params={'steamid':'10000000000000001'},max_response_bytes=1024)
        self.assertEqual(response.json(),{'response':{'games':[]}})
        self.assertEqual(response.status_code,200)
        self.assertIsNone(response.url)
        self.assertEqual(runner.call_args.kwargs['timeout'],8)
        self.assertNotIn('example-not-live',str(runner.call_args.args))
        self.assertNotIn('example-not-live',str(runner.call_args.kwargs['env']))

    @patch("app.utils.steam_quota.reserve", new=lambda: None)
    def test_timeout_becomes_safe_request_exception(self):
        import subprocess,requests
        from app.utils.secure_http import steam_owned_games_get
        with patch('app.utils.secure_http.subprocess.run',side_effect=subprocess.TimeoutExpired('fixed-worker',8)):
            with self.assertRaises(requests.RequestException) as error:
                steam_owned_games_get('example-not-live',max_response_bytes=1024)
        self.assertNotIn('example-not-live',str(error.exception))

    def test_fixed_worker_does_not_redirect_or_inherit_proxies(self):
        from app.utils import steam_library_worker
        response=MagicMock();response.__enter__.return_value=response
        response.status_code=200;response.headers={}
        response.iter_content.return_value=[b'{"response":{"games":[]}}']
        session=MagicMock();session.__enter__.return_value=session;session.get.return_value=response
        with patch.object(steam_library_worker.requests,'Session',return_value=session):
            result=steam_library_worker.fetch({'maximum':1024,'params':{'steamid':'10000000000000001','key':'example-not-live'}})
        self.assertEqual(result['status'],200)
        self.assertFalse(session.trust_env)
        self.assertEqual(session.get.call_args.args[0],'https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/')
        self.assertFalse(session.get.call_args.kwargs['allow_redirects'])
        self.assertEqual(session.get.call_args.kwargs['timeout'],(2,2))

    def test_oversized_provider_response_is_rejected(self):
        from app.utils import steam_library_worker
        response=MagicMock();response.__enter__.return_value=response
        response.status_code=200;response.headers={};response.iter_content.return_value=[b'x'*1025]
        session=MagicMock();session.__enter__.return_value=session;session.get.return_value=response
        with patch.object(steam_library_worker.requests,'Session',return_value=session):
            with self.assertRaises(ValueError):steam_library_worker.fetch({'maximum':1024,'params':{}})
