"""Native audience/consent regression cases, isolated SQLite only."""
import json
from unittest.mock import patch

from django.test import SimpleTestCase
from sqlalchemy import update, text

from . import game_data, service, schema as s
from .protocol import SCOPES, GAME_READ_SCOPE, GAME_ANALYZE_SCOPE, ALLOWED_SCOPES, SCOPE_STORAGE_MAX, scopes
from . import tests as fixtures


class NativeGameDataTests(SimpleTestCase):
    db = fixtures.TrackerTests.db
    authorization = fixtures.TrackerTests.authorization
    issue = fixtures.TrackerTests.issue

    def setUp(self):
        fixtures.TrackerTests.setUp(self)
        with self.engine.begin() as db:
            for name in ('is_vip','is_mod','is_admin'):
                db.execute(text('ALTER TABLE web_users ADD COLUMN '+name+' INTEGER DEFAULT 0'))

    def register(self, db):
        db.execute(update(s.clients).values(scopes=scopes(' '.join((*SCOPES,GAME_READ_SCOPE,GAME_ANALYZE_SCOPE)))))

    def headers(self, token):
        return {'HTTP_AUTHORIZATION':'Bearer '+token['access_token'],
                'HTTP_X_APP_VERSION':'1.0.24','HTTP_X_QUESTLOG_PROTOCOL':'1'}

    def test_all_supported_scopes_fit_explicitly_migrated_storage(self):
        self.assertEqual(SCOPE_STORAGE_MAX,256)
        self.assertLessEqual(len(scopes(' '.join(ALLOWED_SCOPES))),SCOPE_STORAGE_MAX)
        for table in (s.clients,s.grants,s.authorizations):
            self.assertEqual(table.c.scopes.type.length,SCOPE_STORAGE_MAX)

    def test_public_discovery_reports_unregistered_not_enabled_by_source(self):
        with patch('app.alfador_tracker.views.session',self.db):
            response=game_data.discovery(self.factory.get('/'))
        value=json.loads(response.content)
        self.assertTrue(value['enabled'])
        self.assertFalse(value['read_scope_registered'])
        self.assertFalse(value['analyze_scope_registered'])

    def test_existing_read_grant_does_not_gain_game_data_access(self):
        with self.db() as db:
            token,_=self.issue(db)
            self.register(db)
        with patch('app.alfador_tracker.views.session',self.db):
            response=game_data.manifest(self.factory.get('/',**self.headers(token)),'err')
        self.assertEqual(response.status_code,403)

    def test_existing_profile_grant_cannot_use_new_discovery(self):
        from . import discovery
        with self.db() as db:
            token,_=self.issue(db)
            self.register(db)
        with patch('app.alfador_tracker.views.session',self.db):
            response=discovery.manifest(self.factory.get('/',**self.headers(token)))
        self.assertEqual(response.status_code,403)

    def test_native_discovery_uses_catalog_consent_not_private_steam_authority(self):
        from . import discovery
        with self.db() as db:
            self.register(db)
            token,_=self.issue(db,scope=GAME_READ_SCOPE)
        with patch('app.alfador_tracker.views.session',self.db):
            response=discovery.manifest(self.factory.get('/',**self.headers(token)))
        self.assertEqual(response.status_code,200)
        value=json.loads(response.content)
        self.assertEqual(value['igdb']['required_scope'],GAME_READ_SCOPE)
        self.assertFalse(value['steamquest']['supported'])
        self.assertEqual(response['Cache-Control'],'no-store')

    @patch('app.alfador_tracker.discovery.dispatch',return_value={'schema':'example','results':[]})
    def test_native_discovery_passes_only_authenticated_owner_and_checks_revocation(self,dispatch):
        from . import discovery
        with self.db() as db:
            self.register(db)
            token,_=self.issue(db,scope=GAME_READ_SCOPE)
        with patch('app.alfador_tracker.views.session',self.db):
            response=discovery.catalog(self.factory.get('/?q=Example',**self.headers(token)))
        self.assertEqual(response.status_code,200)
        self.assertEqual(dispatch.call_args.args[2],1)
        def revoke(*args,**kwargs):
            with self.db() as db:
                service.revoke(db,{'client_id':'alfador-tracker-windows','token':token['refresh_token']})
            return {'schema':'example','results':[]}
        dispatch.side_effect=revoke
        with patch('app.alfador_tracker.views.session',self.db):
            response=discovery.catalog(self.factory.get('/?q=Example',**self.headers(token)))
        self.assertEqual(response.status_code,401)

    @patch('app.alfador_tracker.game_data.dispatch',return_value={'schema':'example','intelligence':{}})
    def test_fresh_explicit_scopes_work_and_final_revoke_blocks_response(self, dispatch):
        with self.db() as db:
            self.register(db)
            token,_=self.issue(db,scope=' '.join((*SCOPES,GAME_READ_SCOPE,GAME_ANALYZE_SCOPE)))
        with patch('app.alfador_tracker.views.session',self.db):
            response=game_data.manifest(self.factory.get('/',**self.headers(token)),'err')
        self.assertEqual(response.status_code,200)
        self.assertEqual(dispatch.call_args.kwargs['owner'],1)
        self.assertEqual(response['Cache-Control'],'no-store')
        def revoke(*args,**kwargs):
            with self.db() as db:
                service.revoke(db,{'client_id':'alfador-tracker-windows','token':token['refresh_token']})
            return {'schema':'example','intelligence':{}}
        dispatch.side_effect=revoke
        with patch('app.alfador_tracker.views.session',self.db):
            response=game_data.manifest(self.factory.get('/',**self.headers(token)),'err')
        self.assertEqual(response.status_code,401)

    def test_core_and_browser_credentials_never_substitute_for_native_grant(self):
        with patch('app.alfador_tracker.views.session',self.db):
            response=game_data.manifest(self.factory.get('/',HTTP_AUTHORIZATION='Bearer example_core_not_native'),'err')
        self.assertEqual(response.status_code,401)
        request=self.factory.get('/',HTTP_X_LISTENER_KEY='example_legacy_not_native')
        response=game_data.manifest(request,'err')
        self.assertEqual(response.status_code,400)

    @patch('app.alfador_tracker.game_data.dispatch')
    def test_public_calculate_scope_alone_cannot_read_private_intelligence(self, dispatch):
        with self.db() as db:
            self.register(db)
            token,_=self.issue(db,scope=' '.join((GAME_READ_SCOPE,GAME_ANALYZE_SCOPE)))
        request=self.factory.post('/',data='{}',content_type='application/json',**self.headers(token))
        with patch('app.alfador_tracker.views.session',self.db):
            response=game_data.intelligence(request,'err','trends')
        self.assertEqual(response.status_code,403)
        dispatch.assert_not_called()

    def test_client_links_do_not_direct_native_credentials_to_core_endpoints(self):
        value=game_data._desktop_links({'agent_actions':{'url':'/api/v1/corvus/x/'},
            'records_url':'/api/v1/corvus/games/err/records/',
            'canonical_url':'https://questlog.casual-heroes.com/soulslike/database/'})
        self.assertNotIn('agent_actions',value)
        self.assertTrue(value['records_url'].startswith('/api/v1/alfador-tracker/'))
        self.assertTrue(value['canonical_url'].startswith('https://'))

    @patch('app.alfador_tracker.game_data.dispatch',return_value={'schema':'example'})
    def test_native_intelligence_translates_only_the_authenticated_owners_opaque_ids(self, dispatch):
        with self.db() as db:
            self.register(db)
            token,_=self.issue(db,scope=' '.join((*SCOPES,GAME_READ_SCOPE,GAME_ANALYZE_SCOPE)))
            db.execute(s.resources.insert().values(id='j'*32,owner_id=1,kind='journey',game='err',source_id='1'))
            db.execute(s.resources.insert().values(id='k'*32,owner_id=2,kind='journey',game='err',source_id='2'))
        for identity,expected in (('j'*32,200),('k'*32,404),(1,404)):
            with self.subTest(expected=expected):
                request=self.factory.post('/',data=json.dumps({'journey_id':identity}),
                    content_type='application/json',**self.headers(token))
                with patch('app.alfador_tracker.views.session',self.db):
                    response=game_data.intelligence(request,'err','boss-walls')
                self.assertEqual(response.status_code,expected)
        self.assertEqual(dispatch.call_count,1)
        self.assertEqual(json.loads(dispatch.call_args.args[0].body)['journey_id'],1)

    def test_openapi_extension_has_exact_native_scope_and_no_mutation_methods(self):
        from .openapi_game_data import document
        spec=document()
        self.assertEqual(spec['openapi'],'3.1.0')
        for path,operations in spec['paths'].items():
            self.assertTrue(path.startswith(('/api/v1/alfador-tracker/games/','/api/v1/alfador-tracker/discovery/')))
            self.assertLessEqual(set(operations),{'get','post'})
            for operation in operations.values():
                self.assertIn(operation['x-required-scope'],{GAME_READ_SCOPE,GAME_ANALYZE_SCOPE})
        json.dumps(spec,allow_nan=False)

    def test_all_game_owned_reads_require_both_fresh_data_and_resource_scope(self):
        with self.db() as db:
            self.register(db)
            token,_=self.issue(db,scope=GAME_READ_SCOPE)
        for game,kind in [('enshrouded','builds'),('nrftw','journeys'),('ffxiv','characters')]:
            with self.subTest(game=game),patch('app.alfador_tracker.views.session',self.db):
                response=game_data.owned(self.factory.get('/',**self.headers(token)),game,kind)
                self.assertEqual(response.status_code,403)

    def test_saved_calculation_does_not_turn_public_calculate_into_private_read(self):
        with self.db() as db:
            self.register(db)
            token,_=self.issue(db,scope=GAME_ANALYZE_SCOPE)
        request=self.factory.post('/',data='{}',content_type='application/json',**self.headers(token))
        with patch('app.alfador_tracker.views.session',self.db):
            response=game_data.saved_calculate(request,'enshrouded','x'*32,'snapshot')
        self.assertEqual(response.status_code,403)

    @patch('app.corvus_gateway.game_services.authorize_game')
    def test_new_game_native_detail_is_owner_bound_and_plain_read_only(self,access):
        with self.db() as db:
            self.register(db)
            token,_=self.issue(db,scope=' '.join((GAME_READ_SCOPE,SCOPES[1])))
            db.execute(text('CREATE TABLE sl_wiki_builds (id INTEGER,user_id INTEGER,game_id TEXT,name TEXT,state_json TEXT)'))
            db.execute(text("INSERT INTO sl_wiki_builds VALUES (1,1,'enshrouded','Example','{}'),(2,2,'enshrouded','Foreign','{}')"))
        with patch('app.alfador_tracker.views.session',self.db):
            response=game_data.owned(self.factory.get('/',**self.headers(token)),'enshrouded','builds')
        payload=json.loads(response.content)
        self.assertEqual(response.status_code,200)
        self.assertEqual(len(payload['results']),1)
        self.assertEqual(payload['results'][0]['data']['name'],'Example')
        opaque=payload['results'][0]['id']
        self.assertIsInstance(opaque,str)
        with patch('app.alfador_tracker.views.session',self.db):
            response=game_data.owned(self.factory.get('/?field=state',**self.headers(token)),
                'enshrouded','builds',public_id=opaque,data_only=True)
        self.assertEqual(response.status_code,200)
        self.assertEqual(json.loads(response.content)['data'],{})
