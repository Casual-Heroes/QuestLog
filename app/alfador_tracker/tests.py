"""Isolated account/auth contract tests; no production credentials or writes."""
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch
import json
import secrets
import time
from urllib.parse import urlencode, urlsplit, parse_qs

from django.test import SimpleTestCase, RequestFactory, Client, override_settings
from sqlalchemy import create_engine, MetaData, Table, Column, Integer, String, Text, select, insert, update, text
from sqlalchemy.orm import Session

from . import schema as s, service, reads, views
from .protocol import CLIENT, AUDIENCE, SCOPES, TrackerError, challenge, opaque, digest


class TrackerTests(SimpleTestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://')
        s.metadata.create_all(self.engine)
        meta=MetaData()
        self.users=Table('web_users',meta,Column('id',Integer,primary_key=True),
            Column('username',String),Column('is_banned',Integer),Column('is_disabled',Integer),Column('listener_api_key',String))
        for name in reads.TABLES.values():
            Table(name,meta,*(Column(k,Integer if k=='id' or k.endswith('_id') or k in reads.STATS or k=='total_level' else Text,
                primary_key=k=='id') for k in ('user_id',*reads.BASE,*reads.EXTRA)))
        Table('sl_collection_sessions',meta,Column('user_id',Integer),Column('is_archived',Integer,default=0),
            *(Column(k,Integer if k in ('id','build_id','death_count','listener_session_sec','app_session_sec','is_paused') else Text,
                      primary_key=k=='id') for k in reads.JOURNEY_COLUMNS))
        Table('sl_session_bosses',meta,Column('id',Integer,primary_key=True),Column('session_id',Integer),
              Column('boss_key',String),Column('boss_name',String),Column('is_defeated',Integer))
        for name in ('sl_weapons','sl_armor','sl_talismans','sl_classes','sl_spells'):
            Table(name,meta,Column('id',Integer,primary_key=True),Column('name',String),Column('game',String))
        meta.create_all(self.engine)
        with self.engine.begin() as db:
            db.execute(insert(self.users),[dict(id=i,username=f'Test{i}',is_banned=0,is_disabled=0,listener_api_key='original-'+str(i)) for i in (1,2)])
            db.execute(insert(s.clients).values(client_id=CLIENT,enabled=True,allowed_owners='[1,2]',
                scopes=' '.join(SCOPES),minimum_version='1.0.15',policy_version=1,updated_at=1))
            for i in (1,2):
                values={k:None for k in (*reads.BASE,*reads.EXTRA)}
                values.update(id=i,name='Saved build',total_level=140,updated_at='1700000000',**{k:10 for k in reads.STATS})
                values['id']=i;values['spells']='[]'
                db.execute(meta.tables['sl_err_builds'].insert().values(user_id=i,**values))
                db.execute(meta.tables['sl_collection_sessions'].insert().values(id=i,user_id=i,build_name='Journey',
                    game='elden_ring',game_mode='err',started_at='1700000000',ended_at=None,death_count=3,
                    listener_session_sec=20,app_session_sec=30,timing_mode='app',is_paused=1))
                db.execute(meta.tables['sl_session_bosses'].insert().values(id=i,session_id=i,boss_key='boss',boss_name='Boss',is_defeated=1))
        self.factory=RequestFactory()
        self.now=int(time.time())
        self.addCleanup(self.engine.dispose)

    @contextmanager
    def db(self):
        with Session(self.engine,expire_on_commit=False) as db:
            try:yield db;db.commit()
            except Exception:db.rollback();raise

    def authorization(self,db,owner=1,scope=None):
        verifier=secrets.token_urlsafe(32);state=secrets.token_urlsafe(32)
        data=dict(response_type='code',client_id=CLIENT,redirect_uri='http://127.0.0.1:49152/alfador-tracker/callback',
            scope=scope or ' '.join(SCOPES),state=state,code_challenge=challenge(verifier),
            code_challenge_method='S256',app_version='1.0.15',protocol_version='1')
        transaction=service.begin_authorization(db,data,'browser',owner=owner,now=self.now)
        return transaction,data,verifier

    def issue(self,db,owner=1,installation=None,scope=None):
        transaction,data,verifier=self.authorization(db,owner,scope)
        _,query=service.consent(db,transaction,'browser',owner,'approve',data['scope'],now=self.now)
        exchange=dict(grant_type='authorization_code',client_id=CLIENT,code=query['code'],state=data['state'],
            code_verifier=verifier,redirect_uri=data['redirect_uri'],installation_id=installation or opaque(),device_name='Test device')
        token=service.exchange(db,exchange,app_version='1.0.15',protocol_version='1',now=self.now)
        return token,exchange

    def authenticated(self,db,token,scope=SCOPES[0],**kwargs):
        return service.authenticate(db,token['access_token'],scope,'1.0.15','1',now=self.now,**kwargs)

    def test_signin_does_not_rotate_legacy_key_and_code_is_single_use(self):
        with self.db() as db:
            token,exchange=self.issue(db)
            self.assertEqual(self.authenticated(db,token).owner,1)
            self.assertEqual(db.execute(select(self.users.c.listener_api_key).where(self.users.c.id==1)).scalar_one(),'original-1')
            with self.assertRaises(TrackerError):service.exchange(db,exchange,app_version='1.0.15',protocol_version='1',now=self.now)

    def test_invalid_state_pkce_and_redirect_cannot_consume_code(self):
        with self.db() as db:
            transaction,data,verifier=self.authorization(db)
            _,query=service.consent(db,transaction,'browser',1,'approve',data['scope'],now=self.now)
            value=dict(client_id=CLIENT,code=query['code'],state=data['state'],code_verifier=verifier,
                redirect_uri=data['redirect_uri'],installation_id=opaque(),device_name='Test')
            for key,invalid in (('state','wrong'),('code_verifier','short'),('client_id','questlink-windows'),('redirect_uri','http://example.invalid/')):
                with self.subTest(key=key),self.assertRaises(TrackerError):
                    service.exchange(db,{**value,key:invalid},app_version='1.0.15',protocol_version='1',now=self.now)
            self.assertTrue(service.exchange(db,value,app_version='1.0.15',protocol_version='1',now=self.now))

    def test_denial_and_wrong_browser_do_not_issue_a_credential(self):
        with self.db() as db:
            transaction,data,_=self.authorization(db)
            with self.assertRaises(TrackerError):service.authorization(db,transaction,'other-browser',owner=1,now=self.now)
            _,query=service.consent(db,transaction,'browser',1,'deny',data['scope'],now=self.now)
            self.assertEqual(query['error'],'access_denied')
            self.assertEqual(db.execute(select(s.credentials)).all(),[])

    def test_two_devices_and_other_owner_are_independent(self):
        with self.db() as db:
            installation=opaque()
            one,_=self.issue(db,installation=installation)
            other,_=self.issue(db,owner=2,installation=installation)
            two,_=self.issue(db)
            self.assertEqual(self.authenticated(db,one).owner,1)
            self.assertEqual(self.authenticated(db,other).owner,2)
            service.revoke(db,{'client_id':CLIENT,'token':two['refresh_token']},now=self.now)
            self.assertEqual(self.authenticated(db,one).owner,1)
            with self.assertRaises(TrackerError):self.authenticated(db,two)

    def test_same_installation_label_cannot_take_over_another_family(self):
        with self.db() as db:
            install=opaque();old,_=self.issue(db,installation=install);other,_=self.issue(db)
            new,_=self.issue(db,installation=install)
            self.assertTrue(self.authenticated(db,old))
            self.assertTrue(self.authenticated(db,new));self.assertTrue(self.authenticated(db,other))

    def test_browser_device_revoke_is_owner_bound(self):
        with self.db() as db:
            own,_=self.issue(db);foreign,_=self.issue(db,owner=2)
        with patch.object(views,'session',self.db),patch.object(views,'get_web_user',return_value=SimpleNamespace(id=1)):
            for grant,status in ((foreign['device_grant_id'],404),(own['device_grant_id'],302)):
                request=self.factory.post('/alfador-tracker/devices/',urlencode({'grant_id':grant,'decision':'revoke'}),
                    content_type='application/x-www-form-urlencoded')
                request._dont_enforce_csrf_checks=True
                response=views.devices(request)
                self.assertEqual(response.status_code,status)
                self.assertEqual(response['Cache-Control'],'no-store')
        with self.db() as db:
            self.assertTrue(self.authenticated(db,foreign))
            with self.assertRaises(TrackerError):self.authenticated(db,own)

    def test_device_family_limit_cannot_be_bypassed_with_same_label(self):
        with self.db() as db:
            label=opaque()
            connections = [self.issue(db, installation=label)[0] for _ in range(50)]
            with self.assertRaises(TrackerError) as raised:
                self.issue(db, installation=label)
            self.assertEqual(raised.exception.code, 'device_limit')
            self.assertEqual(raised.exception.status,409)
            self.issue(db, owner=2)
            service.revoke(db, {'client_id': CLIENT, 'token': connections[0]['refresh_token']}, now=self.now)
            self.issue(db, installation=label)
            db.execute(update(s.grants).where(s.grants.c.id == connections[1]['device_grant_id'])
                .values(idle_expires_at=self.now))
            self.issue(db, installation=label)

    @override_settings(TEMPLATES=[{
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': ['app/questlog_web/templates'],
        'OPTIONS': {'loaders': [
            ('django.template.loaders.locmem.Loader', {
                'questlog_web/base_web.html': '{% block web_content %}{% endblock %}',
            }),
            'django.template.loaders.filesystem.Loader',
        ]},
    }])
    def test_device_page_shows_all_fifty_owned_connections(self):
        with self.db() as db:
            own = [self.issue(db)[0]['device_grant_id'] for _ in range(50)]
            foreign = self.issue(db, owner=2)[0]['device_grant_id']
        request = self.factory.get('/alfador-tracker/devices/')
        with patch.object(views, 'session', self.db), patch.object(
            views, 'get_web_user', return_value=SimpleNamespace(id=1)
        ):
            response = views.devices(request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Cache-Control'], 'no-store')
        for grant in own:
            self.assertContains(response, grant)
        self.assertNotContains(response, foreign)

    def test_refresh_rotation_and_replay_revoke_family(self):
        with self.db() as db:
            token,_=self.issue(db)
            data={'client_id':CLIENT,'refresh_token':token['refresh_token']}
            replacement=service.refresh(db,data,app_version='1.0.15',protocol_version='1',now=self.now+1)
            self.assertTrue(self.authenticated(db,replacement))
            with self.assertRaises(TrackerError) as raised:
                service.refresh(db,data,app_version='1.0.15',protocol_version='1',now=self.now+2)
            self.assertTrue(raised.exception.persist)
            with self.assertRaises(TrackerError):self.authenticated(db,replacement)

    def test_expired_code_access_and_absolute_grant_are_rejected(self):
        with self.db() as db:
            token,exchange=self.issue(db)
            with self.assertRaises(TrackerError):
                service.authenticate(db,token['access_token'],SCOPES[0],'1.0.15','1',now=self.now+601)
            db.execute(update(s.grants).values(absolute_expires_at=self.now))
            with self.assertRaises(TrackerError):self.authenticated(db,token)

    def test_wrong_audience_disabled_account_and_scope_rejected(self):
        with self.db() as db:
            token,_=self.issue(db,scope=SCOPES[0])
            with self.assertRaises(TrackerError) as raised:self.authenticated(db,token,SCOPES[1])
            self.assertEqual(raised.exception.status,403)
            db.execute(update(s.grants).where(s.grants.c.id==token['device_grant_id']).values(audience='corvus'))
            with self.assertRaises(TrackerError):self.authenticated(db,token)
            db.execute(update(s.grants).values(audience=AUDIENCE))
            db.execute(update(self.users).where(self.users.c.id==1).values(is_disabled=1))
            with self.assertRaises(TrackerError):self.authenticated(db,token)

    def test_owner_scope_restriction_and_final_revocation_recheck(self):
        with self.db() as db:
            token,_=self.issue(db)
            principal=self.authenticated(db,token)
            service.revoke(db,{'client_id':CLIENT,'token':token['refresh_token']},now=self.now)
            with self.assertRaises(TrackerError):self.authenticated(db,token,final=True)
            self.assertEqual(principal.owner,1)

    def test_foreign_and_missing_objects_are_indistinguishable(self):
        with self.db() as db:
            foreign=reads.resource_id(db,2,'build','err',2)
            for value in (foreign,opaque()):
                with self.assertRaises(TrackerError) as raised:reads.build_detail(db,1,value)
                self.assertEqual((raised.exception.code,raised.exception.status),('not_found',404))
            foreign=reads.resource_id(db,2,'journey','err',2)
            with self.assertRaises(TrackerError):reads.journey_detail(db,1,foreign)

    def test_read_projections_contain_no_legacy_capabilities(self):
        with self.db() as db,patch.object(reads,'_catalog',return_value={}):
            listing=reads.builds(db,1,{})
            self.assertEqual(len(listing['items']),1)
            detail=reads.build_detail(db,1,listing['items'][0]['id'])
            self.assertEqual(detail['rune_level'],140)
            self.assertEqual(detail['revision'],listing['items'][0]['revision'])
            journeys=reads.journeys(db,1,{})
            value=reads.journey_detail(db,1,journeys['items'][0]['id'])
            self.assertIsNone(value['updated_at']);self.assertTrue(value['is_paused'])
            payload=json.dumps([detail,value])
            for forbidden in ('listener_api_key','share_token','session_token','overlay_','user_id'):
                self.assertNotIn(forbidden,payload)

    def test_cursor_owner_kind_and_filter_are_bound(self):
        cursor=reads._cursor(1,'builds','err',25)
        self.assertLessEqual(len(cursor),256)
        self.assertEqual(reads.page_input(1,'builds',{'game':'err','cursor':cursor})[2],25)
        for owner,kind,game in ((2,'builds','err'),(1,'journeys','err'),(1,'builds','elden_ring')):
            with self.assertRaises(TrackerError):reads.page_input(owner,kind,{'game':game,'cursor':cursor})

    def test_rate_counter_is_persistently_bounded(self):
        with self.db() as db:
            service.rate(db,'test',1,now=self.now)
            with self.assertRaises(TrackerError) as raised:service.rate(db,'test',1,now=self.now)
            self.assertEqual(raised.exception.status,429)

    def test_api_requires_exact_native_bearer_and_returns_private_errors(self):
        with patch.object(views,'session',self.db):
            response=views.profile(self.factory.get('/api/v1/alfador-tracker/me/profile/'))
            self.assertEqual(response.status_code,401);self.assertEqual(response['Cache-Control'],'no-store')
            response=views.profile(self.factory.get('/',HTTP_X_LISTENER_KEY='legacy'))
            self.assertEqual(response.status_code,400)
            response=views.profile(self.factory.post('/'))
            self.assertEqual(response.status_code,405)

    def test_api_profile_scoped_read_works_with_no_core(self):
        with self.db() as db:token,_=self.issue(db)
        with patch.object(views,'session',self.db):
            request=self.factory.get('/',HTTP_AUTHORIZATION='Bearer '+token['access_token'],
                HTTP_X_APP_VERSION='1.0.15',HTTP_X_QUESTLOG_PROTOCOL='1')
            response=views.profile(request)
            self.assertEqual(response.status_code,200)
            self.assertEqual(set(json.loads(response.content)),{'schema','subject_id','display_name','revision','observed_at'})

    def test_native_unknown_duplicate_fields_and_scope_expansion_fail(self):
        with patch.object(views,'session',self.db):
            for body in ('grant_type=refresh_token&client_id=x&client_id=y',
                         'grant_type=refresh_token&client_id='+CLIENT+'&refresh_token=x&owner_id=2'):
                request=self.factory.post('/',body,content_type='application/x-www-form-urlencoded',
                    HTTP_X_APP_VERSION='1.0.15',HTTP_X_QUESTLOG_PROTOCOL='1')
                self.assertEqual(views.token(request).status_code,400)
            response=views.token(self.factory.post('/',{},content_type='application/json'))
            self.assertEqual(response.status_code,415)

    def test_invalid_native_requests_still_consume_rate_budget(self):
        # All requests must remain in one fixed window, even at a minute boundary.
        with patch.object(views,'session',self.db),patch.object(service.time,'time',return_value=self.now):
            for _ in range(30):
                response=views.token(self.factory.post('/',{},content_type='application/json'))
                self.assertEqual(response.status_code,415)
            response=views.token(self.factory.post('/',{},content_type='application/json'))
            self.assertEqual(response.status_code,429)

    def test_normal_reads_do_not_consume_public_discovery_budget(self):
        self.now = self.now // 60 * 60 + 1
        with self.db() as db:
            token, _ = self.issue(db)
        with patch.object(views, 'session', self.db), patch.object(service.time, 'time', return_value=self.now) as clock:
            for index in range(32):
                clock.return_value = self.now + index // 10
                response = views.profile(self.factory.get('/', HTTP_AUTHORIZATION='Bearer '+token['access_token'],
                    HTTP_X_APP_VERSION='1.0.31', HTTP_X_QUESTLOG_PROTOCOL='1'))
                self.assertEqual(response.status_code, 200)
            for _ in range(30):
                self.assertEqual(views.manifest(self.factory.get('/')).status_code, 200)
            response = views.manifest(self.factory.get('/'))
            self.assertEqual(response.status_code, 429)
            self.assertEqual(response['Retry-After'], '60')

    def test_public_limit_does_not_block_authenticated_reads(self):
        with self.db() as db:
            token, _ = self.issue(db)
        with patch.object(views, 'session', self.db), patch.object(service.time, 'time', return_value=self.now):
            for _ in range(30):
                self.assertEqual(views.manifest(self.factory.get('/')).status_code, 200)
            self.assertEqual(views.manifest(self.factory.get('/')).status_code, 429)
            response = views.profile(self.factory.get('/', HTTP_AUTHORIZATION='Bearer '+token['access_token'],
                HTTP_X_APP_VERSION='1.0.31', HTTP_X_QUESTLOG_PROTOCOL='1'))
            self.assertEqual(response.status_code, 200)

    def test_authenticated_ip_cap_still_covers_invalid_credentials(self):
        with patch.object(views, 'session', self.db), patch.object(service.time, 'time', return_value=self.now):
            for _ in range(180):
                self.assertEqual(views.profile(self.factory.get('/')).status_code, 401)
            response = views.profile(self.factory.get('/'))
            self.assertEqual(response.status_code, 429)
            self.assertEqual(views.manifest(self.factory.get('/')).status_code, 200)

    def test_redirect_policy_rejects_lan_wildcard_localhost_and_extra_parts(self):
        from .protocol import redirect_uri,scopes
        for uri in ('http://localhost:49152/alfador-tracker/callback','http://192.168.2.154:49152/alfador-tracker/callback',
                    'http://127.0.0.1:49152/other','http://127.0.0.1:49152/alfador-tracker/callback?extra=1',
                    'http://user@127.0.0.1:49152/alfador-tracker/callback'):
            with self.assertRaises(TrackerError):redirect_uri(uri)
        for value in ('tracker:*','tracker:profile:read corvus:read','tracker:profile:read tracker:profile:read'):
            with self.assertRaises(TrackerError):scopes(value)

    def test_disabled_registration_does_not_issue_credentials(self):
        with self.db() as db:
            db.execute(update(s.clients).values(enabled=False))
            with self.assertRaises(TrackerError):self.issue(db)

    def test_ffxiv_producer_pressure_preserves_token_rotation(self):
        from questlog_ffxiv_journeys import expanded_collections, watchlist_producer

        self.enterContext(patch('time.time', return_value=int(time.time())))
        self.enterContext(patch.object(views, 'session', self.db))
        self.enterContext(patch.object(views, 'get_client_ip', return_value='192.0.2.4'))
        # Stop at signature validation. Even rejected requests consume the IP budget.
        self.enterContext(patch.object(watchlist_producer, '_binding',
                                       side_effect=TrackerError('invalid_signature', status=401)))
        with self.db() as db:
            original, _ = self.issue(db)
        for route, count in ((watchlist_producer.snapshots, 16), (expanded_collections.binding_state, 13)):
            for _ in range(count):
                request = self.factory.post('/', b'{}', content_type='application/json', secure=True)
                self.assertEqual(route(request).status_code, 401)
        self.assertEqual(views.manifest(self.factory.get('/')).status_code, 200)
        body = urlencode(dict(client_id=CLIENT, grant_type='refresh_token', refresh_token=original['refresh_token']))
        request = self.factory.post('/', body, content_type='application/x-www-form-urlencoded',
                                    HTTP_X_APP_VERSION='1.0.15', HTTP_X_QUESTLOG_PROTOCOL='1')
        response = views.token(request)
        self.assertEqual(response.status_code, 200)
        with self.db() as db:
            self.authenticated(db, json.loads(response.content))

    def test_api_refresh_reuse_revocation_commits_despite_error(self):
        with self.db() as db:original,_=self.issue(db)
        body=urlencode({'client_id':CLIENT,'grant_type':'refresh_token','refresh_token':original['refresh_token']})
        def request():return self.factory.post('/',body,content_type='application/x-www-form-urlencoded',
            HTTP_X_APP_VERSION='1.0.15',HTTP_X_QUESTLOG_PROTOCOL='1')
        with patch.object(views,'session',self.db):
            first=views.token(request());self.assertEqual(first.status_code,200)
            second=views.token(request());self.assertEqual(second.status_code,400)
        replacement=json.loads(first.content)
        with self.db() as db:
            with self.assertRaises(TrackerError):self.authenticated(db,replacement)

    def test_api_revocation_requires_refresh_hint_and_revokes_family(self):
        with self.db() as db:original,_=self.issue(db)
        def request(fields):
            return self.factory.post('/api/v1/alfador-tracker/revoke/',urlencode(fields),
                content_type='application/x-www-form-urlencoded',
                HTTP_X_APP_VERSION='1.0.15',HTTP_X_QUESTLOG_PROTOCOL='1')
        fields={'client_id':CLIENT,'token':original['refresh_token']}
        with patch.object(views,'session',self.db):
            for value in (fields,{**fields,'token_type_hint':'access_token'}):
                response=views.revoke(request(value))
                self.assertEqual(response.status_code,400)
                self.assertEqual(response['Cache-Control'],'no-store')
                with self.db() as db:self.assertTrue(self.authenticated(db,original))
            valid={**fields,'token_type_hint':'refresh_token'}
            for _ in range(2):
                response=views.revoke(request(valid))
                self.assertEqual(response.status_code,200)
                self.assertEqual(response.content,b'')
                self.assertEqual(response['Cache-Control'],'no-store')
        with self.db() as db:
            with self.assertRaises(TrackerError):self.authenticated(db,original)

    def test_early_request_size_cap_is_applied_before_form_parsing(self):
        from .middleware import TrackerBoundaryMiddleware
        downstream=[]
        middleware=TrackerBoundaryMiddleware(lambda request:downstream.append(True))
        request=self.factory.post('/api/v1/alfador-tracker/token/','x'*8193,content_type='application/x-www-form-urlencoded')
        self.assertEqual(middleware(request).status_code,413)
        self.assertEqual(downstream,[])

    @override_settings(SESSION_ENGINE='django.contrib.sessions.backends.cache',
        CACHES={'default':{'BACKEND':'django.core.cache.backends.locmem.LocMemCache'}},
        MIDDLEWARE=['app.security_middleware.SecurityMiddleware',
                    'django.contrib.sessions.middleware.SessionMiddleware',
                    'csp.middleware.CSPMiddleware',
                    'app.alfador_tracker.middleware.TrackerBoundaryMiddleware',
                    'django.middleware.csrf.CsrfViewMiddleware'],
        TEMPLATES=[{'BACKEND':'django.template.backends.django.DjangoTemplates',
            'DIRS':['app/questlog_web/templates'], 'OPTIONS':{'loaders':[
                ('django.template.loaders.locmem.Loader',{'questlog_web/base_web.html':'<nav>{% if web_user %}Signed in: {{ web_user.username }}{% else %}Sign In{% endif %}</nav>{% block web_content %}{% endblock %}'}),
                'django.template.loaders.filesystem.Loader']}}])
    def test_browser_csrf_required_and_consent_does_not_echo_secrets(self):
        client=Client(enforce_csrf_checks=True)
        owner=SimpleNamespace(id=1,username='Test1',display_name='<script>not executable</script>')
        with patch.object(views,'session',self.db),patch.object(views,'get_web_user',return_value=owner):
            binding=secrets.token_urlsafe(32)
            session=client.session;session['alfador_tracker_browser_binding']=binding;session.save()
            with self.db() as db:
                transaction,data,verifier=self.authorization(db)
                db.execute(update(s.authorizations).where(s.authorizations.c.id==transaction).values(browser_hash=digest(binding)))
            response=client.get('/alfador-tracker/authorize/',{'transaction':transaction},secure=True)
            self.assertEqual(response.status_code,200)
            self.assertEqual(response['Referrer-Policy'],'same-origin')
            self.assertContains(response,'Signed in: Test1')
            self.assertContains(response,'Connecting as')
            self.assertContains(response,'(@Test1)')
            self.assertContains(response,'&lt;script&gt;not executable&lt;/script&gt;')
            self.assertNotContains(response,owner.display_name)
            self.assertNotContains(response,data['state'])
            self.assertNotContains(response,data['code_challenge'])
            policy=response['Content-Security-Policy']
            form_policy=next(x.strip() for x in policy.split(';') if x.strip().startswith('form-action '))
            self.assertIn(data['redirect_uri'],form_policy)
            self.assertIn("'self'",form_policy)
            self.assertNotIn('http://127.0.0.1:*',form_policy)
            devices=client.get('/alfador-tracker/devices/')
            self.assertEqual(devices.status_code,200)
            self.assertContains(devices,'Signed in: Test1')
            self.assertEqual(devices['Cache-Control'],'no-store')
            self.assertEqual(devices['Referrer-Policy'], 'same-origin')
            self.assertNotIn(data['redirect_uri'],devices['Content-Security-Policy'])
            response=client.post('/alfador-tracker/authorize/',{'authorization_request_id':transaction,'decision':'approve','scope':data['scope']})
            self.assertEqual(response.status_code,403)
            self.assertEqual(response['Cache-Control'],'no-store')
            from django.conf import settings
            form=urlencode({
                'authorization_request_id':transaction,'decision':'approve','scope':data['scope'],
                'csrfmiddlewaretoken':client.cookies[settings.CSRF_COOKIE_NAME].value})
            response=client.post('/alfador-tracker/authorize/',form,secure=True,HTTP_ORIGIN='null',
                content_type='application/x-www-form-urlencoded')
            self.assertContains(response,'Return to Alfador Desktop',status_code=403)
            self.assertNotContains(response,'Reload this page',status_code=403)
            response=client.post('/alfador-tracker/authorize/',form,secure=True,HTTP_ORIGIN='https://testserver',
                content_type='application/x-www-form-urlencoded')
            self.assertEqual(response.status_code,303)
            self.assertEqual(response['Referrer-Policy'],'no-referrer')
            self.assertIn(data['redirect_uri'],response['Content-Security-Policy'])
            callback=urlsplit(response['Location'])
            self.assertEqual(callback.scheme+'://'+callback.netloc+callback.path,data['redirect_uri'])
            query=parse_qs(callback.query)
            self.assertEqual(query['state'],[data['state']])
            with self.db() as db:
                tokens=service.exchange(db,{'client_id':CLIENT,'code':query['code'][0],
                    'state':data['state'],'code_verifier':verifier,'redirect_uri':data['redirect_uri'],
                    'installation_id':opaque(),'device_name':'Synthetic browser test'},
                    app_version='1.0.15',protocol_version='1',now=self.now)
                self.assertTrue(self.authenticated(db,tokens))
            devices = client.get('/alfador-tracker/devices/', secure=True)
            self.assertContains(devices, 'Revoke this connection')
            form = urlencode({
                'grant_id': tokens['device_grant_id'], 'decision': 'revoke',
                'csrfmiddlewaretoken': client.cookies[settings.CSRF_COOKIE_NAME].value,
            })
            for origin, status in (('null', 403), ('https://testserver', 302)):
                response = client.post('/alfador-tracker/devices/', form, secure=True, HTTP_ORIGIN=origin,
                                       content_type='application/x-www-form-urlencoded')
                self.assertEqual(response.status_code, status)
            self.assertEqual(response['Location'], '/alfador-tracker/devices/')
            with self.db() as db, self.assertRaises(TrackerError):
                self.authenticated(db, tokens)
