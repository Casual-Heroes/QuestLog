"""OAuth -> exact recovery -> resume on ONE grant; disposable synthetic data."""
import json
import secrets
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlencode,urlsplit,parse_qs
from uuid import uuid4

from django.test import SimpleTestCase,override_settings
from jsonschema import Draft202012Validator
from sqlalchemy import select,update
from . import test_gameplay as fixture,gameplay,recovery,recovery_schema,service,schema,views,consent_ui
from .protocol import (CLIENT,SCOPES,GAMEPLAY_SCOPES,RECOVERY_SCOPE,ENROLLMENT_SCOPE,ALLOWED_SCOPES,
    TrackerError,challenge,cipher)


@override_settings(TEMPLATES=[{'BACKEND':'django.template.backends.django.DjangoTemplates',
    'DIRS':['app/questlog_web/templates'],'OPTIONS':{'loaders':[
        ('django.template.loaders.locmem.Loader',{'questlog_web/base_web.html':'{% block web_content %}{% endblock %}'}),
        'django.template.loaders.filesystem.Loader']}}])
class RecoveryTrackingAuthorizationTests(SimpleTestCase):
    db=fixture.GameplayTests.db
    authorization=fixture.GameplayTests.authorization
    issue=fixture.GameplayTests.issue
    principal_for=fixture.GameplayTests.principal_for
    begin=fixture.GameplayTests.begin
    approve=fixture.GameplayTests.approve
    approved_data=fixture.GameplayTests.approved_data
    consume=fixture.GameplayTests.consume
    read=fixture.GameplayTests.read
    context=fixture.GameplayTests.context
    action=fixture.GameplayTests.action
    pulse=fixture.GameplayTests.pulse

    def setUp(self):
        fixture.GameplayTests.setUp(self)
        recovery_schema.metadata.create_all(self.engine)
        with self.db() as db:db.execute(update(schema.clients).values(scopes=' '.join(ALLOWED_SCOPES)))
        self.owner=SimpleNamespace(id=1,username='Synthetic player',display_name='Synthetic player')
        self.requested=' '.join((*SCOPES,*GAMEPLAY_SCOPES,RECOVERY_SCOPE))

    def request_data(self,**changes):
        self.verifier=secrets.token_urlsafe(32)
        return {'response_type':'code','client_id':CLIENT,
            'redirect_uri':'http://127.0.0.1:49152/alfador-tracker/callback',
            'scope':self.requested,'state':secrets.token_urlsafe(32),'code_challenge':challenge(self.verifier),
            'code_challenge_method':'S256','app_version':'1.0.26','protocol_version':'1',
            'authorization_purpose':'recover_tracking',**changes}

    def browser(self,request):
        request.session={'alfador_tracker_browser_binding':'browser'}
        request._dont_enforce_csrf_checks=True
        with patch.object(views,'session',self.db),patch.object(views,'get_web_user',return_value=self.owner):
            return views.authorize(request)

    def connect(self,flags=None,data=None):
        data=self.request_data() if data is None else data
        response=self.browser(self.factory.get('/alfador-tracker/authorize/',data=data))
        self.assertEqual(response.status_code,302)
        transaction=parse_qs(urlsplit(response['Location']).query)['transaction'][0]
        page=self.browser(self.factory.get('/alfador-tracker/authorize/',data={'transaction':transaction}))
        self.assertEqual(page.status_code,200)
        self.assertIn('Reconnect and continue tracking' if data['authorization_purpose']=='recover_tracking' else 'Connect QuestLog Tracker',page.content.decode())
        self.assertNotIn(data['state'],page.content.decode())
        form={'authorization_request_id':transaction,'decision':'approve','scope':data['scope'],
            'consent_version':consent_ui.VERSION,**({'approve_recovery':'yes','approve_journey_tracking':'yes'} if flags is None else flags)}
        response=self.browser(self.factory.post('/alfador-tracker/authorize/',data=urlencode(form),content_type='application/x-www-form-urlencoded'))
        self.assertEqual(response.status_code,303)
        returned=parse_qs(urlsplit(response['Location']).query)
        self.assertEqual(returned['state'],[data['state']])
        exchange={'grant_type':'authorization_code','client_id':CLIENT,'code':returned['code'][0],
            'state':data['state'],'code_verifier':self.verifier,'redirect_uri':data['redirect_uri'],
            'installation_id':secrets.token_urlsafe(24),'device_name':'Synthetic reconnect device'}
        with self.db() as db:
            token=service.exchange(db,exchange,app_version='1.0.26',protocol_version='1',now=self.now)
            principal=service.authenticate(db,token['access_token'],SCOPES[2],'1.0.26','1',now=self.now)
        return token,principal,exchange

    def recovery_payload(self):
        return {key:self.data[key] for key in ('journey_id','game','release','save_identity',
            'character_identity','save_slot','existing_lock_commitment','preserve_existing_locks')}|{
                'binding_id':self.binding['id'],'binding_revision':self.binding['revision']}

    def test_one_grant_recovery_resume_heartbeat_and_death_without_second_signin(self):
        self.action('start');self.pulse()
        token,new,exchange=self.connect()
        self.assertTrue({RECOVERY_SCOPE,*GAMEPLAY_SCOPES}<=new.scopes)
        with self.db() as db:
            request=recovery.begin(db,new,self.recovery_payload(),str(uuid4()),now=self.now)
            recovery.review(db,1,request['id'],'approve',now=self.now)
            approved=recovery.get(db,new,request['id'],now=self.now)
        with self.db() as db:
            receipt=recovery.consume(db,new,request['id'],{'approval_permit':approved['approval_permit'],
                'existing_lock_commitment':self.data['existing_lock_commitment'],'preserved_existing_locks':True},
                str(uuid4()),now=self.now)
        self.assertEqual(receipt['state'],'disarmed');self.assertFalse(receipt['tracking_activated'])
        with self.db() as db:
            count=len(db.execute(select(schema.grants.c.id)).all())
            frame=gameplay.read(db,new,self.public,now=self.ms)
            self.assertEqual(frame['state'],'disarmed')
            with self.assertRaises(TrackerError):gameplay.read(db,self.principal,self.public,now=self.ms)
            payload={key:frame[key] for key in ('game','release','binding_id','binding_revision')}
            resumed=gameplay.control(db,new,self.public,{**payload,'expected_revision':frame['progress_revision'],
                'action':'resume'},str(uuid4()),now=self.ms)
            self.assertEqual(resumed['timer_command'],'hold')
            pulse=gameplay.heartbeat(db,new,self.public,{**payload,'epoch':resumed['epoch'],'sequence':1,'game_running':True},now=self.ms)
            result=gameplay.ingest(db,new,self.public,{**payload,'expected_revision':pulse['progress_revision'],
                'events':[{'event_id':str(uuid4()),'kind':'death','boss_key':None,'observed_at':self.data_time()}]},str(uuid4()),now=self.ms+2000)
            self.assertEqual(result['total_deaths'],4)
            self.assertEqual(len(db.execute(select(schema.grants.c.id)).all()),count)
            self.assertEqual(service.authenticate(db,token['access_token'],GAMEPLAY_SCOPES[0],'1.0.26','1',now=self.now).grant,new.grant)
        with self.assertRaises(TrackerError):
            with self.db() as db:service.exchange(db,exchange,app_version='1.0.26',protocol_version='1',now=self.now)

    def data_time(self):
        from .reads import timestamp
        return timestamp((self.ms+2000)/1000)

    def test_partial_consent_never_transfers_to_a_recovery_only_grant_in_tracking_flow(self):
        for flags in ({'approve_recovery':'yes'},{'approve_journey_tracking':'yes'},{}):
            _,principal,_=self.connect(flags)
            self.assertNotIn(RECOVERY_SCOPE,principal.scopes)
            with self.assertRaises(TrackerError):
                with self.db() as db:recovery.begin(db,principal,self.recovery_payload(),str(uuid4()),now=self.now)

    def test_normal_combined_signin_still_strips_recovery(self):
        _,principal,_=self.connect(data=self.request_data(authorization_purpose='connect'))
        self.assertNotIn(RECOVERY_SCOPE,principal.scopes)
        self.assertIn(GAMEPLAY_SCOPES[0],principal.scopes)

    def test_server_bound_purpose_cannot_be_promoted_by_post_or_swapped_envelope(self):
        with self.db() as db:
            first=service.begin_authorization(db,self.request_data(authorization_purpose='connect'),'browser',owner=1,now=self.now)
            second=service.begin_authorization(db,self.request_data(),'browser',owner=1,now=self.now)
            a=db.execute(select(schema.authorizations).where(schema.authorizations.c.id==first)).mappings().one()
            b=db.execute(select(schema.authorizations).where(schema.authorizations.c.id==second)).mappings().one()
            self.assertEqual(service.authorization_context(a)['purpose'],'connect')
            self.assertEqual(service.authorization_context(b)['purpose'],'recover_tracking')
            with self.assertRaises(TrackerError):service.authorization_context({**dict(a),'state_encrypted':b['state_encrypted']})
        post={'authorization_request_id':first,'decision':'approve','scope':self.requested,
            'consent_version':consent_ui.VERSION,'authorization_purpose':'recover_tracking','approve_recovery':'yes','approve_journey_tracking':'yes'}
        response=self.browser(self.factory.post('/alfador-tracker/authorize/',data=urlencode(post),content_type='application/x-www-form-urlencoded'))
        self.assertEqual(response.status_code,400)

    def test_invalid_purpose_dependencies_and_new_enrollment_combination_rejected(self):
        for changes in ({'authorization_purpose':'wrong'}, {'scope':' '.join((*SCOPES,RECOVERY_SCOPE))},
            {'scope':self.requested+' '+ENROLLMENT_SCOPE}):
            with self.assertRaises(TrackerError):
                with self.db() as db:service.begin_authorization(db,self.request_data(**changes),'browser',owner=1,now=self.now)

    def test_legacy_pending_state_and_new_manifest_schema(self):
        from .openapi_enrollment import document
        with self.db() as db:
            data=self.request_data(authorization_purpose='connect')
            tx=service.begin_authorization(db,data,'browser',owner=1,now=self.now)
            row=db.execute(select(schema.authorizations).where(schema.authorizations.c.id==tx)).mappings().one()
            raw={**dict(row),'state_encrypted':cipher().encrypt(data['state'].encode()).decode()}
            self.assertEqual(service.authorization_context(raw),{'state':data['state'],'purpose':'connect'})
            manifest=recovery.authorization_descriptor(db)
        spec=document()
        Draft202012Validator(spec['components']['schemas']['RecoveryAuthorizationManifest']).validate(manifest)
        self.assertTrue(manifest['enabled']);self.assertFalse(manifest['scope_elevation'])
