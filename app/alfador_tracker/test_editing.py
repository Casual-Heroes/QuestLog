"""Build editing tests on isolated SQLite fixtures, never production builds."""
from copy import deepcopy
import json
from types import SimpleNamespace
from urllib.parse import urlencode
from unittest.mock import patch

from django.test import SimpleTestCase
from sqlalchemy import text,update,select

from . import tests as tracker_fixtures
from . import editing,reads,views,service,schema as s
from .protocol import SCOPES,BUILD_WRITE_SCOPE,TrackerError,opaque


class BuildEditingTests(SimpleTestCase):
    db=tracker_fixtures.TrackerTests.db
    authorization=tracker_fixtures.TrackerTests.authorization
    issue=tracker_fixtures.TrackerTests.issue
    authenticated=tracker_fixtures.TrackerTests.authenticated

    def setUp(self):
        tracker_fixtures.TrackerTests.setUp(self)
        with self.engine.begin() as db:
            db.execute(text('ALTER TABLE web_users ADD COLUMN email_verified INTEGER DEFAULT 1'))
            for table in reads.TABLES.values():
                for field,kind,default in (('description','TEXT',"''"),('level_override_enabled','INTEGER','0'),
                    ('playstyle_tag','TEXT',"'pve'"),('is_public','INTEGER','0'),('scadutree_level','INTEGER','0')):
                    db.execute(text(f'ALTER TABLE {table} ADD COLUMN {field} {kind} DEFAULT {default}'))
            db.execute(text('CREATE TABLE sl_er_build_history (id INTEGER PRIMARY KEY,game_key TEXT,build_id INTEGER,version_number INTEGER,payload_json TEXT,changes_json TEXT,change_reason TEXT,created_at INTEGER,UNIQUE(game_key,build_id,version_number))'))
        self.addCleanup(editing._talisman_groups.cache_clear)
        self.real_records=editing._records
        self.catalog_patch=patch.object(editing,'_records',return_value=[]);self.catalog_patch.start();self.addCleanup(self.catalog_patch.stop)

    def own(self,db,owner=1,source=1):return reads.resource_id(db,owner,'build','err',source)

    def payload(self,db,public):
        current=editing.editor(db,1,public)
        return {'game':current['game'],'expected_revision':current['revision'],'build':deepcopy(current['build'])}

    def test_full_round_trip_saves_history_and_preserves_visibility_and_legacy_keys(self):
        with self.db() as db:
            public=self.own(db);payload=self.payload(db,public);payload['build']['name']='New name'
            result=editing.save(db,1,public,payload)
            self.assertNotEqual(result['revision'],payload['expected_revision'])
            self.assertEqual(result['build']['name'],'New name')
            self.assertEqual(result['history_version'],2)
            self.assertNotIn('share_token',json.dumps(result))
            self.assertNotIn('is_public',result['build'])
            self.assertEqual(db.execute(text('SELECT listener_api_key FROM web_users WHERE id=1')).scalar_one(),'original-1')
            self.assertEqual(db.execute(text('SELECT is_public FROM sl_err_builds WHERE id=1')).scalar_one(),0)

    def test_stale_revision_and_wrong_game_do_not_overwrite(self):
        with self.db() as db:
            public=self.own(db);payload=self.payload(db,public)
            db.execute(text("UPDATE sl_err_builds SET description='web edit' WHERE id=1"))
            with self.assertRaises(TrackerError) as raised:editing.save(db,1,public,payload)
            self.assertEqual(raised.exception.code,'revision_conflict')
            payload=self.payload(db,public);payload['game']='elden_ring'
            with self.assertRaises(TrackerError) as raised:editing.save(db,1,public,payload)
            self.assertEqual(raised.exception.code,'game_mismatch')
            self.assertEqual(db.execute(text('SELECT COUNT(*) FROM sl_er_build_history')).scalar_one(),0)

    def test_cross_owner_missing_and_game_mapping_are_bound(self):
        with self.db() as db:
            foreign=self.own(db,2,2)
            for public in (foreign,opaque()):
                for function in (lambda:editing.editor(db,1,public),lambda:editing.save(db,1,public,{'game':'err','expected_revision':'0'*64,'build':{}})):
                    with self.assertRaises(TrackerError) as raised:function()
                    self.assertEqual((raised.exception.code,raised.exception.status),('not_found',404))

    def test_unknown_missing_server_owned_and_non_integral_values_are_rejected(self):
        with self.db() as db:
            public=self.own(db);base=self.payload(db,public)
            for change in ({'user_id':2},{'is_public':True},{'share_token':'not-a-token'},{'vigor':1.5},{'vigor':True}):
                value=deepcopy(base);value['build'].update(change)
                with self.assertRaises(TrackerError):editing.save(db,1,public,value)
            value=deepcopy(base);value['build'].pop('spells')
            with self.assertRaises(TrackerError):editing.save(db,1,public,value)

    def test_wrong_game_item_wrong_slot_and_upgrade_constraints_fail_closed(self):
        with self.db() as db:
            public=self.own(db);value=self.payload(db,public)
            value['build']['rh1_weapon_id']=123
            with self.assertRaises(TrackerError):editing.save(db,1,public,value)
            value=self.payload(db,public);value['build']['helm_id']=12
            with patch.object(editing,'_records',return_value=[{'selection_value':12,'slot':'chest','name':'Chest','details':{}}]):
                with self.assertRaises(TrackerError):editing.save(db,1,public,value)
            value=self.payload(db,public);value['build']['weapon_upgrade_levels']={'rh1':26}
            with self.assertRaises(TrackerError):editing.save(db,1,public,value)

    def test_read_grant_cannot_write_and_policy_registration_does_not_elevate_it(self):
        with self.db() as db:
            token,_=self.issue(db);public=self.own(db);value=self.payload(db,public)
            db.execute(update(s.clients).values(scopes=' '.join((*SCOPES,BUILD_WRITE_SCOPE))))
        with patch.object(views,'session',self.db):
            request=self.factory.put('/',json.dumps(value),content_type='application/json',HTTP_AUTHORIZATION='Bearer '+token['access_token'],HTTP_X_APP_VERSION='1.0.15',HTTP_X_QUESTLOG_PROTOCOL='1')
            response=views.build_update(request,public)
            self.assertEqual(response.status_code,403)
            self.assertEqual(response['Cache-Control'],'no-store')

    def test_explicit_new_grant_can_save_and_revoked_token_cannot(self):
        with self.db() as db:
            db.execute(update(s.clients).values(scopes=' '.join((*SCOPES,BUILD_WRITE_SCOPE))))
            token,_=self.issue(db,scope=SCOPES[1]+' '+BUILD_WRITE_SCOPE)
            public=self.own(db);value=self.payload(db,public);value['build']['name']='Desktop edit'
        def request():return self.factory.put('/',json.dumps(value),content_type='application/json',HTTP_AUTHORIZATION='Bearer '+token['access_token'],HTTP_X_APP_VERSION='1.0.15',HTTP_X_QUESTLOG_PROTOCOL='1')
        with patch.object(views,'session',self.db):
            response=views.build_update(request(),public)
            self.assertEqual(response.status_code,200)
            self.assertEqual(json.loads(response.content)['build']['name'],'Desktop edit')
            self.assertEqual(views.build_update(request(),public).status_code,409)
        with self.db() as db:service.revoke(db,{'client_id':'alfador-tracker-windows','token':token['refresh_token']},now=self.now)
        with patch.object(views,'session',self.db):self.assertEqual(views.build_update(request(),public).status_code,401)

    def test_foreign_core_token_cookie_origin_duplicate_json_and_size_are_rejected(self):
        with self.db() as db:
            db.execute(update(s.clients).values(scopes=' '.join((*SCOPES,BUILD_WRITE_SCOPE))))
            token,_=self.issue(db,scope=SCOPES[1]+' '+BUILD_WRITE_SCOPE);public=self.own(db)
        headers={'HTTP_AUTHORIZATION':'Bearer '+token['access_token'],'HTTP_X_APP_VERSION':'1.0.15','HTTP_X_QUESTLOG_PROTOCOL':'1'}
        with patch.object(views,'session',self.db):
            for body in ('{"game":"err","game":"elden_ring"}','x'*65537):
                response=views.build_update(self.factory.put('/',body,content_type='application/json',**headers),public)
                self.assertIn(response.status_code,(400,413))
            for extra in ({'HTTP_ORIGIN':'https://example.invalid'},{'HTTP_COOKIE':'sessionid=synthetic'},{'HTTP_AUTHORIZATION':'Bearer corvus-test'}):
                response=views.build_update(self.factory.put('/','{}',content_type='application/json',**{**headers,**extra}),public)
                self.assertIn(response.status_code,(400,401))

    def test_icon_boundary_accepts_only_staged_same_game_paths(self):
        from .icons import item_icon
        for value in ('https://evil.invalid/x','//evil.invalid/x','/api/soulslike/site-media/elden_ring/icons/x.webp/', '/api/soulslike/site-media/err/../secret'):
            with patch('app.questlog_web.er_err_site_release.item_icon_url',return_value=value):self.assertIsNone(item_icon('err','weapons','Test'))
        with patch('app.questlog_web.er_err_site_release.item_icon_url',return_value='/api/soulslike/site-media/err/icons/weapon/a.webp/'):
            self.assertTrue(item_icon('err','weapons','Test'))

    def test_final_authorization_denial_rolls_back_build_and_history(self):
        with self.db() as db:
            db.execute(update(s.clients).values(scopes=' '.join((*SCOPES,BUILD_WRITE_SCOPE))))
            token,_=self.issue(db,scope=SCOPES[1]+' '+BUILD_WRITE_SCOPE);public=self.own(db);value=self.payload(db,public)
        value['build']['name']='Must roll back'
        authenticate=service.authenticate
        def final_denial(*args,**kwargs):
            if kwargs.get('final'):raise TrackerError('invalid_token',status=401)
            return authenticate(*args,**kwargs)
        with patch.object(views,'session',self.db),patch.object(service,'authenticate',side_effect=final_denial):
            request=self.factory.put('/',json.dumps(value),content_type='application/json',HTTP_AUTHORIZATION='Bearer '+token['access_token'],HTTP_X_APP_VERSION='1.0.15',HTTP_X_QUESTLOG_PROTOCOL='1')
            self.assertEqual(views.build_update(request,public).status_code,401)
        with self.db() as db:
            self.assertEqual(db.execute(text('SELECT name FROM sl_err_builds WHERE id=1')).scalar_one(),'Saved build')
            self.assertEqual(db.execute(text('SELECT COUNT(*) FROM sl_er_build_history')).scalar_one(),0)

    def test_allowlist_catalog_query_and_slot_filtering(self):
        records=[{'id':'a','selection_value':1,'name':'Helmet','slot':'helm','category':'armor','details':{},'icon_url':None},
                 {'id':'b','selection_value':2,'name':'Chest','slot':'chest','category':'armor','details':{},'icon_url':None}]
        with self.db() as db,patch.object(editing,'_records',return_value=records):
            response=editing.picker(db,{'game':'err','category':'armor','slot':'helm','limit':'1'})
            self.assertEqual([r['name'] for r in response['items']],['Helmet'])
            for query in ({'game':'other','category':'armor'},{'game':'err','category':'web_users'},
                          {'game':'err','category':'armor','owner':'2'},{'game':'err','category':'armor','limit':'10000'}):
                with self.assertRaises(TrackerError):editing.picker(db,query)

    def test_curio_and_talisman_conflicts_use_exact_catalog_values(self):
        def records(db,game,category):
            if category=='curios':return [{'selection_value':'Academy','name':'Academy','details':{'choices':[{},{}]}}]
            if category=='talismans':return [{'selection_value':1,'name':'A'},{'selection_value':2,'name':'B'}]
            return []
        with self.db() as db,patch.object(editing,'_records',side_effect=records),patch.object(editing,'_talisman_groups',return_value={'a':10,'b':10}):
            public=self.own(db);value=self.payload(db,public)
            value['build']['curio_selections']={'Academy':{'effectIndex':2,'active':True}}
            with self.assertRaises(TrackerError):editing.save(db,1,public,value)
            value=self.payload(db,public);value['build']['talisman_1_id']=1;value['build']['talisman_2_id']=2
            with self.assertRaises(TrackerError):editing.save(db,1,public,value)

    def test_build_text_uses_site_encoding_and_editor_round_trips_plain_text(self):
        with self.db() as db:
            public=self.own(db);value=self.payload(db,public);value['build']['description']='<script>literal text</script>'
            result=editing.save(db,1,public,value)
            self.assertEqual(result['build']['description'],value['build']['description'])
            stored=db.execute(text('SELECT description FROM sl_err_builds WHERE id=1')).scalar_one()
            self.assertNotIn('<script>',stored)
            self.assertIn('&lt;script&gt;',stored)

    def test_editor_and_catalog_openapi_are_executable_response_contracts(self):
        from pathlib import Path
        from jsonschema import Draft202012Validator
        spec=json.loads(Path(views.__file__).with_name('openapi.json').read_text())
        Draft202012Validator.check_schema(spec['components']['schemas']['EditorERR'])
        def check(name,value):
            Draft202012Validator({'$ref':'#/components/schemas/'+name,'components':spec['components']}).validate(value)
        with self.db() as db:
            public=self.own(db);check('BuildEditor',editing.editor(db,1,public))
            value=self.payload(db,public);value['build']['name']='Schema save'
            check('BuildSaveRequest',value);check('BuildSaveResult',editing.save(db,1,public,value))
            check('TrackerCatalog',editing.picker(db,{'game':'err','category':'weapons'}))

    def test_operator_write_registration_is_required_and_read_defaults_unchanged(self):
        from .protocol import scopes
        self.assertNotIn(BUILD_WRITE_SCOPE,SCOPES)
        with self.db() as db:
            with self.assertRaises(TrackerError):self.authorization(db,scope=SCOPES[1]+' '+BUILD_WRITE_SCOPE)
        with self.assertRaises(TrackerError):scopes(BUILD_WRITE_SCOPE)

    def test_browser_requires_separate_unchecked_write_approval(self):
        for checked in (False,True):
            with self.db() as db:
                db.execute(update(s.clients).values(scopes=' '.join((*SCOPES,BUILD_WRITE_SCOPE))))
                transaction,data,_=self.authorization(db,scope=SCOPES[1]+' '+BUILD_WRITE_SCOPE)
            fields={'authorization_request_id':transaction,'decision':'approve','scope':data['scope']}
            if checked:fields['approve_build_write']='yes'
            request=self.factory.post('/alfador-tracker/authorize/',urlencode(fields),content_type='application/x-www-form-urlencoded')
            request.session={'alfador_tracker_browser_binding':'browser'};request._dont_enforce_csrf_checks=True
            with patch.object(views,'session',self.db),patch.object(views,'get_web_user',return_value=SimpleNamespace(id=1)):
                response=views.authorize(request)
                self.assertEqual(response.status_code,303)
            with self.db() as db:
                granted=db.execute(select(s.authorizations.c.scopes).where(s.authorizations.c.id==transaction)).scalar_one().split()
                self.assertEqual(BUILD_WRITE_SCOPE in granted,checked)
                self.assertIn(SCOPES[1],granted)

    def test_legacy_manifest_shape_and_read_scopes_are_unchanged(self):
        with self.db() as db:
            db.execute(update(s.clients).values(scopes=' '.join((*SCOPES,BUILD_WRITE_SCOPE))))
        with patch.object(views,'session',self.db):
            response=views.manifest(self.factory.get('/'))
            payload=json.loads(response.content)
            self.assertEqual(payload['scopes'],list(SCOPES))
            self.assertNotIn('build_editor',payload)
            new=json.loads(views.editor_manifest(self.factory.get('/')).content)
            self.assertTrue(new['write_scope_registered'])
            self.assertTrue(new['requires_new_explicit_consent'])

    def test_openapi_generator_is_current_and_scope_dependency_is_declared(self):
        from pathlib import Path
        from .openapi_editing import extend
        spec=json.loads(Path(views.__file__).with_name('openapi.json').read_text())
        self.assertEqual(extend(spec),spec)
        self.assertNotIn('icon_url',spec['components']['schemas']['Item']['properties'])
        allowed=spec['components']['schemas']['TokenResponse']['properties']['scope']['enum']
        self.assertNotIn(BUILD_WRITE_SCOPE,allowed)
        self.assertIn(SCOPES[1]+' '+BUILD_WRITE_SCOPE,allowed)

    def test_write_requires_verified_email_but_reads_still_work(self):
        with self.db() as db:
            db.execute(update(s.clients).values(scopes=' '.join((*SCOPES,BUILD_WRITE_SCOPE))))
            token,_=self.issue(db,scope=SCOPES[1]+' '+BUILD_WRITE_SCOPE)
            db.execute(text('UPDATE web_users SET email_verified=0 WHERE id=1'))
            self.assertTrue(self.authenticated(db,token,SCOPES[1]))
            with self.assertRaises(TrackerError) as raised:self.authenticated(db,token,BUILD_WRITE_SCOPE)
            self.assertEqual(raised.exception.code,'verify_email')

    def test_legacy_null_update_time_can_be_saved_without_false_conflict(self):
        with self.db() as db:
            db.execute(text('UPDATE sl_err_builds SET updated_at=NULL WHERE id=1'))
            public=self.own(db);value=self.payload(db,public)
            self.assertEqual(editing.save(db,1,public,value)['build']['name'],'Saved build')

    def test_invalid_legacy_json_is_not_silently_cleared_by_editor(self):
        with self.db() as db:
            db.execute(text("UPDATE sl_err_builds SET curio_selections='not-json' WHERE id=1"))
            public=self.own(db)
            with self.assertRaises(TrackerError) as raised:editing.editor(db,1,public)
            self.assertEqual(raised.exception.code,'legacy_build_requires_review')
            self.assertEqual(db.execute(text('SELECT curio_selections FROM sl_err_builds WHERE id=1')).scalar_one(),'not-json')

    def test_vanilla_editor_round_trip_uses_its_own_table_and_schema(self):
        from pathlib import Path
        from jsonschema import Draft202012Validator
        spec=json.loads(Path(views.__file__).with_name('openapi.json').read_text())
        with self.db() as db:
            db.execute(text('INSERT INTO sl_er_builds SELECT * FROM sl_err_builds WHERE id=1'))
            public=reads.resource_id(db,1,'build','elden_ring',1)
            before=editing.editor(db,1,public)
            self.assertNotIn('curio_selections',before['build'])
            value={'game':'elden_ring','expected_revision':before['revision'],'build':before['build']}
            value['build']['name']='Vanilla edit'
            after=editing.save(db,1,public,value)
            Draft202012Validator({'$ref':'#/components/schemas/BuildSaveResult','components':spec['components']}).validate(after)
            self.assertEqual(after['game'],'elden_ring')
            self.assertEqual(db.execute(text('SELECT name FROM sl_err_builds WHERE id=1')).scalar_one(),'Saved build')

    def test_two_open_editors_cannot_overwrite_the_first_accepted_save(self):
        with self.db() as db:
            public=self.own(db);first=self.payload(db,public);second=self.payload(db,public)
            first['build']['name']='First accepted edit'
            editing.save(db,1,public,first)
            second['build']['name']='Stale second edit'
            with self.assertRaises(TrackerError) as raised:editing.save(db,1,public,second)
            self.assertEqual(raised.exception.code,'revision_conflict')
            self.assertEqual(db.execute(text('SELECT name FROM sl_err_builds WHERE id=1')).scalar_one(),'First accepted edit')

    def test_middleware_larger_body_exception_is_exact_save_path_only(self):
        from django.http import HttpResponse
        from .middleware import TrackerBoundaryMiddleware
        middleware=TrackerBoundaryMiddleware(lambda request:HttpResponse(status=204))
        public='a'*32
        for method,path,status in (
                ('put',f'/api/v1/alfador-tracker/me/builds/{public}/save/',204),
                ('post',f'/api/v1/alfador-tracker/me/builds/{public}/save/',413),
                ('put',f'/api/v1/alfador-tracker/me/builds/{public}/editor/',413),
                ('post','/api/v1/alfador-tracker/token/',413)):
            request=getattr(self.factory,method)(path,'x'*9000,content_type='application/json')
            self.assertEqual(middleware(request).status_code,status)

    def test_class_picker_uses_current_site_regulation_floors_not_legacy_sql_stats(self):
        from unittest.mock import MagicMock
        db=MagicMock()
        db.execute.return_value.mappings.return_value=[{'id':1,'name':'Class','starting_level':1,**{key:1 for key in reads.STATS}}]
        profile={'level':10,**{key:15 for key in reads.STATS}}
        with patch('app.questlog_web.views_pages._sl_class_minimum_profile',return_value=profile),patch.object(editing,'item_icon',return_value=None):
            # Bypass this fixture's empty-catalog patch for the actual adapter.
            rows=self.real_records(db,'err','classes')
        self.assertEqual(rows[0]['details']['starting_level'],10)
        self.assertEqual(rows[0]['details']['vigor'],15)

    def test_curio_and_rune_hydration_is_category_qualified_even_with_same_name(self):
        def records(db,game,category):
            if category in ('curios','runeforging'):
                return [{'id':category+'-fixture','name':'Shared example name','selection_value':'Shared example name',
                    'category':category,'slot':None,'icon_url':None,'details':{}}]
            return []
        with self.db() as db,patch.object(editing,'_records',side_effect=records):
            db.execute(text('UPDATE sl_err_builds SET curio_selections=:curios,rune_inventory=:runes WHERE id=1'),
                {'curios':json.dumps({'Shared example name':{'effectIndex':0,'active':False}}),
                 'runes':json.dumps([{'name':'Shared example name','copies':0}])})
            value=editing.editor(db,1,self.own(db))
            items={item['field']:item for item in value['items']}
            for category in ('curios','runeforging'):
                self.assertEqual(items[category]['item']['category'],category)
                self.assertEqual(items[category]['resolution'],'resolved')
            self.assertFalse(value['build']['curio_selections']['Shared example name']['active'])
            self.assertEqual(value['build']['rune_inventory'][0]['copies'],0)

    def test_complete_err_round_trip_preserves_fortunes_curios_runes_and_gear(self):
        from app.questlog_web import soulslike_saved_equipment as gear
        def records(db,game,category):
            selections={'armor':(950000,'Fingerprint Helm',{'slot':'helm'}),
                'talismans':(8060,'Aged One',{}),'fortunes':('Heretic','Heretic',{}),
                'curios':('Dragonscale','Dragonscale',{}),
                'runeforging':('Example Rune','Example Rune',{})}
            if category not in selections:return []
            value,name,extra=selections[category]
            return [{'id':category,'selection_value':value,'name':name,'category':category,
                'icon_url':None,'details':{'choices':[{},{}],'max_forge_level':3,
                    'rune_category':'stat','effect':'Example effect'},**extra}]
        with self.db() as db,patch.object(editing,'_records',side_effect=records),patch.object(gear,'_catalog',return_value=({},{})):
            for table in ('sl_armor','sl_talismans'):
                db.execute(text(f'CREATE TABLE IF NOT EXISTS {table} (id INTEGER,game TEXT,name TEXT)'))
            curios={'Dragonscale':{'effectIndex':1,'active':True,'collapsed':False}}
            runes=[{'name':'Example Rune','copies':2,'category':'stat','effect':'Example effect','max_copies':3}]
            db.execute(text('UPDATE sl_err_builds SET helm_id=950000,talisman_1_id=8060,fortune_name=:fortune,curio_selections=:curios,rune_inventory=:runes WHERE id=1'),
                {'fortune':'Heretic','curios':json.dumps(curios),'runes':json.dumps(runes)})
            public=self.own(db);payload=self.payload(db,public)
            before=deepcopy(payload['build'])
            result=editing.save(db,1,public,payload)
            self.assertEqual(result['build'],before)
            stored=db.execute(text('SELECT * FROM sl_err_builds WHERE id=1')).mappings().one()
            self.assertEqual(stored['fortune_name'],'Heretic')
            self.assertEqual(json.loads(stored['curio_selections']),curios)
            self.assertEqual(json.loads(stored['rune_inventory']),runes)
            self.assertEqual((stored['helm_id'],stored['talisman_1_id']),(950000,8060))

    def test_shipped_synthetic_examples_are_complete_editor_responses_not_real_resources(self):
        from pathlib import Path
        from jsonschema import Draft202012Validator,FormatChecker
        root=Path(__file__).resolve().parents[2]
        spec=json.loads((root/'app/alfador_tracker/openapi.json').read_text())
        for name,game in (('er','elden_ring'),('err','err')):
            value=json.loads((root/f'deploy/alfador-tracker/examples/editor-{name}.json').read_text())
            validator=Draft202012Validator({'$ref':'#/components/schemas/BuildEditor','components':spec['components']},format_checker=FormatChecker())
            self.assertEqual(list(validator.iter_errors(value)),[])
            self.assertTrue(value['id'].startswith('example_'))
            self.assertEqual(value['game'],game)
            self.assertNotIn('is_public',value['build'])
            with self.db() as db:
                with self.assertRaises(TrackerError) as raised:editing.editor(db,1,value['id'])
                self.assertEqual(raised.exception.status,404)

    def test_operator_write_registration_preserves_owners_state_and_existing_grants(self):
        from django.core.management import call_command
        import io
        with self.db() as db:
            token,_=self.issue(db)
            before=db.execute(select(s.clients)).mappings().one()
            grant_scopes=db.execute(select(s.grants.c.scopes)).scalar_one()
        with patch('app.management.commands.manage_alfador_tracker.session',self.db):
            call_command('manage_alfador_tracker','allow-build-write',confirm_log_redaction=True,stdout=io.StringIO())
        with self.db() as db:
            after=db.execute(select(s.clients)).mappings().one()
            for field in ('allowed_owners','enabled','minimum_version','policy_version'):
                self.assertEqual(after[field],before[field])
            self.assertIn(BUILD_WRITE_SCOPE,after['scopes'].split())
            self.assertEqual(db.execute(select(s.grants.c.scopes)).scalar_one(),grant_scopes)
            with self.assertRaises(TrackerError):self.authenticated(db,token,BUILD_WRITE_SCOPE)

    def test_operator_cannot_enable_a_disabled_client_as_write_registration_side_effect(self):
        from django.core.management import call_command,CommandError
        import io
        with self.db() as db:db.execute(update(s.clients).values(enabled=False))
        with patch('app.management.commands.manage_alfador_tracker.session',self.db),self.assertRaises(CommandError):
            call_command('manage_alfador_tracker','allow-build-write',confirm_log_redaction=True,stdout=io.StringIO())
        with self.db() as db:
            row=db.execute(select(s.clients)).mappings().one()
            self.assertFalse(row['enabled']);self.assertNotIn(BUILD_WRITE_SCOPE,row['scopes'].split())
