"""Independent Desktop lifecycle tests; disposable data, never player Journeys."""
import json
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from django.core.management import call_command
from django.test import SimpleTestCase
from sqlalchemy import event, text, update, select

from . import tests as fixtures
from . import journeys, reads, service, views, schema as s
from .protocol import SCOPES, BUILD_WRITE_SCOPE, JOURNEY_LIFECYCLE_SCOPE, TrackerError, opaque, scopes


class JourneyLifecycleTests(SimpleTestCase):
    db=fixtures.TrackerTests.db
    authorization=fixtures.TrackerTests.authorization
    issue=fixtures.TrackerTests.issue
    authenticated=fixtures.TrackerTests.authenticated

    def setUp(self):
        fixtures.TrackerTests.setUp(self)
        with self.engine.begin() as db:
            db.execute(text('ALTER TABLE web_users ADD COLUMN email_verified INTEGER DEFAULT 1'))
            for name,kind in (
                ('session_token','TEXT'),('is_hardcore','INTEGER DEFAULT 0'),('is_public','INTEGER DEFAULT 0'),
                ('leaderboard_submitted_at','INTEGER'),('lifetime_playtime_sec','INTEGER DEFAULT 600'),
                ('session_start_ts','INTEGER'),('current_life_start','INTEGER'),('hollow_entered_at','INTEGER'),
                ('listener_game_running','INTEGER'),('listener_last_ping','INTEGER'),
                ('game_stopped_at','INTEGER'),('session_paused_at','INTEGER'),
                ('session_death_count','INTEGER DEFAULT 2'),('total_survival_sec','INTEGER DEFAULT 50'),
                ('longest_life_sec','INTEGER DEFAULT 70'),('hollow_streak','INTEGER DEFAULT 0'),
                ('time_in_hollow_sec','INTEGER DEFAULT 0'),('session_type','TEXT'),
                ('rage_pct','INTEGER DEFAULT 0'),('hollow_boss_kills','INTEGER DEFAULT 0'),
                ('reset_count','INTEGER DEFAULT 0'),('undo_count','INTEGER DEFAULT 0'),
                ('hc_score','INTEGER DEFAULT 0'),('hc_completed','INTEGER DEFAULT 0')):
                db.execute(text(f'ALTER TABLE sl_collection_sessions ADD COLUMN {name} {kind}'))
            db.execute(text("UPDATE sl_collection_sessions SET session_token='fixture-'||id, timing_mode='manual', session_start_ts=:start, current_life_start=:start, is_paused=0"),{'start':self.now-100})
            db.execute(text('ALTER TABLE sl_session_bosses ADD COLUMN defeated_at INTEGER'))
            db.execute(text('CREATE TABLE sl_death_events (session_id INTEGER,boss_name TEXT,boss_key TEXT)'))
            db.execute(text('CREATE TABLE sl_tournament_entries (session_id INTEGER)'))
            db.execute(text('CREATE TABLE sl_leaderboard_entries (session_id INTEGER)'))
            db.execute(update(s.clients).values(scopes=' '.join((*SCOPES,JOURNEY_LIFECYCLE_SCOPE))))
        # SQLite equivalent for the unchanged MySQL binary-comparison query.
        @event.listens_for(self.engine,'before_cursor_execute',retval=True)
        def binary_compare(connection,cursor,statement,parameters,context,executemany):
            return statement.replace('BINARY ',''),parameters
        for target,kwargs in (
            ('app.questlog_web.views_soulslike.close_play_session',{'return_value':('fixture-sitting',True)}),
            ('app.questlog_web.views_soulslike.close_active_run_build_segment',{'return_value':False}),
            ('app.questlog_web.views_soulslike._auto_enter_tournaments',{}),
            ('app.questlog_web.legacy_history.record_legacy_history',{})):
            mock=patch(target,**kwargs);mock.start();self.addCleanup(mock.stop)

    def own(self,db,owner=1,source=1,game='err'):
        return reads.resource_id(db,owner,'journey',game,source)

    def payload(self,db,public,action):
        state=journeys.lifecycle(db,1,public)
        return {'game':state['game'],'expected_revision':state['revision'],'action':action}

    def request(self,raw,public,payload=None,method='post',**headers):
        path=f'/api/v1/alfador-tracker/me/journeys/{public}/lifecycle/'
        request=getattr(self.factory,method)(path, data=json.dumps(payload) if payload is not None else '',
            content_type='application/json',HTTP_AUTHORIZATION='Bearer '+raw,
            HTTP_X_APP_VERSION='1.0.23',HTTP_X_QUESTLOG_PROTOCOL='1',**headers)
        with patch.object(views,'session',self.db):
            return views.journey_lifecycle_dispatch(request,public)

    def test_actual_end_reopen_round_trip_preserves_progress_and_is_visible_in_reads(self):
        for game in ('err','elden_ring'):
            with self.subTest(game=game):
                with self.db() as db:
                    db.execute(text("UPDATE sl_collection_sessions SET game_mode=:mode WHERE id=1"),{'mode':'err' if game=='err' else 'vanilla'})
                    public=self.own(db,game=game)
                    token,_=self.issue(db,scope=SCOPES[2]+' '+JOURNEY_LIFECYCLE_SCOPE)
                    payload=self.payload(db,public,'end')
                ended=self.request(token['access_token'],public,payload)
                self.assertEqual(ended.status_code,200,ended.content)
                self.assertEqual(json.loads(ended.content)['status'],'completed')
                with self.db() as db:
                    row=db.execute(text('SELECT * FROM sl_collection_sessions WHERE id=1')).mappings().one()
                    self.assertEqual(row['death_count'],3)
                    self.assertGreaterEqual(row['lifetime_playtime_sec'],700)
                    total=row['lifetime_playtime_sec']
                    self.assertEqual(reads.journey_detail(db,1,public)['status'],'completed')
                    payload=self.payload(db,public,'reopen')
                reopened=self.request(token['access_token'],public,payload)
                self.assertEqual(reopened.status_code,200,reopened.content)
                result=json.loads(reopened.content)
                self.assertEqual(result['status'],'active')
                self.assertNotIn('fixture-',reopened.content.decode())
                self.assertEqual(reopened['Cache-Control'],'no-store')
                with self.db() as db:
                    self.assertEqual(reads.journey_detail(db,1,public)['status'],'active')
                    self.assertEqual(next(x for x in reads.journeys(db,1,{'game':game})['items'] if x['id']==public)['status'],'active')
                    row=db.execute(text('SELECT * FROM sl_collection_sessions WHERE id=1')).mappings().one()
                    self.assertEqual(row['lifetime_playtime_sec'],total)
                    self.assertIsNone(row['session_start_ts'])
                    self.assertEqual(db.execute(text('SELECT SUM(is_defeated) FROM sl_session_bosses WHERE session_id=1')).scalar(),1)

    def test_existing_read_only_or_build_write_permissions_do_not_authorize_lifecycle(self):
        with self.db() as db:
            public=self.own(db);token,_=self.issue(db)
            payload=self.payload(db,public,'end')
        self.assertEqual(self.request(token['access_token'],public,payload).status_code,403)
        self.assertEqual(self.request(token['access_token'],public,method='get').status_code,200)
        with self.db() as db:
            db.execute(update(s.clients).values(scopes=' '.join((*SCOPES,BUILD_WRITE_SCOPE,JOURNEY_LIFECYCLE_SCOPE))))
            build_token,_=self.issue(db,scope=SCOPES[1]+' '+BUILD_WRITE_SCOPE)
        self.assertEqual(self.request(build_token['access_token'],public,payload).status_code,403)
        with self.db() as db:self.assertIsNone(db.execute(text('SELECT ended_at FROM sl_collection_sessions WHERE id=1')).scalar())

    def test_foreign_missing_wrong_game_and_stale_revisions_fail_without_writes(self):
        with self.db() as db:
            public=self.own(db);foreign=self.own(db,2,2)
            token,_=self.issue(db,scope=SCOPES[2]+' '+JOURNEY_LIFECYCLE_SCOPE)
            payload=self.payload(db,public,'end')
        for target,data,status in ((foreign,payload,404),(opaque(),payload,404),
                                   (public,{**payload,'game':'elden_ring'},409),
                                   (public,{**payload,'expected_revision':'0'*64},409)):
            self.assertEqual(self.request(token['access_token'],target,data).status_code,status)
        self.assertEqual(self.request(token['access_token'],public,payload).status_code,200)
        self.assertEqual(self.request(token['access_token'],public,payload).status_code,409)

    def test_deleted_records_hidden_from_all_reads_and_transitions(self):
        with self.db() as db:
            public=self.own(db);token,_=self.issue(db,scope=SCOPES[2]+' '+JOURNEY_LIFECYCLE_SCOPE)
            payload=self.payload(db,public,'end')
            db.execute(text('UPDATE sl_collection_sessions SET is_archived=2 WHERE id=1'))
            self.assertEqual(reads.journeys(db,1,{})['items'],[])
            with self.assertRaises(TrackerError):reads.journey_detail(db,1,public)
        self.assertEqual(self.request(token['access_token'],public,method='get').status_code,404)
        self.assertEqual(self.request(token['access_token'],public,payload).status_code,404)

    def test_finalized_records_have_no_reopen_action(self):
        with self.db() as db:
            public=self.own(db)
            db.execute(text('UPDATE sl_collection_sessions SET ended_at=123,is_hardcore=1 WHERE id=1'))
            state=journeys.lifecycle(db,1,public)
            self.assertEqual(state['allowed_actions'],[])
            self.assertEqual(state['reopen_blocked_reason'],'finalized_hardcore')

    def test_competition_entry_blocks_reopen_even_without_submission_timestamp(self):
        for table,reason in (('sl_tournament_entries','tournament_submission'),('sl_leaderboard_entries','leaderboard_submission')):
            with self.subTest(table=table),self.db() as db:
                public=self.own(db)
                db.execute(text('UPDATE sl_collection_sessions SET ended_at=123 WHERE id=1'))
                db.execute(text(f'INSERT INTO {table} VALUES (1)'))
                state=journeys.lifecycle(db,1,public)
                self.assertEqual(state['allowed_actions'],[])
                self.assertEqual(state['reopen_blocked_reason'],reason)
                db.execute(text(f'DELETE FROM {table}'))

    def test_readonly_heartbeat_changes_do_not_invalidate_lifecycle_revision(self):
        with self.db() as db:
            public=self.own(db);before=journeys.lifecycle(db,1,public)
            db.execute(text('UPDATE sl_collection_sessions SET listener_last_ping=123,death_count=4 WHERE id=1'))
            self.assertEqual(journeys.lifecycle(db,1,public)['revision'],before['revision'])

    def test_separate_browser_checkbox_required_for_lifecycle_consent(self):
        from types import SimpleNamespace
        from urllib.parse import urlencode
        for checked in (False,True):
            with self.db() as db:
                transaction,data,_=self.authorization(db,scope=SCOPES[2]+' '+JOURNEY_LIFECYCLE_SCOPE)
            fields={'authorization_request_id':transaction,'decision':'approve','scope':data['scope']}
            if checked:fields['approve_journey_lifecycle']='yes'
            request=self.factory.post('/alfador-tracker/authorize/',urlencode(fields),content_type='application/x-www-form-urlencoded')
            request.session={'alfador_tracker_browser_binding':'browser'}
            request._dont_enforce_csrf_checks=True
            with patch.object(views,'session',self.db),patch.object(views,'get_web_user',return_value=SimpleNamespace(id=1)):
                self.assertEqual(views.authorize(request).status_code,303)
            with self.db() as db:
                granted=db.execute(select(s.authorizations.c.scopes).where(s.authorizations.c.id==transaction)).scalar_one().split()
                self.assertEqual(JOURNEY_LIFECYCLE_SCOPE in granted,checked)
                self.assertIn(SCOPES[2],granted)

    def test_oversize_and_duplicate_json_rejected_before_transition(self):
        with self.db() as db:
            public=self.own(db);token,_=self.issue(db,scope=SCOPES[2]+' '+JOURNEY_LIFECYCLE_SCOPE)
        for body,status in (('x'*1025,413),('{"action":"end","action":"reopen"}',400),('[]',400)):
            request=self.factory.post('/',body,content_type='application/json',
                HTTP_AUTHORIZATION='Bearer '+token['access_token'],HTTP_X_APP_VERSION='1.0.23',HTTP_X_QUESTLOG_PROTOCOL='1')
            with patch.object(views,'session',self.db):
                self.assertEqual(views.journey_transition(request,public).status_code,status)

    def test_strict_inputs_and_cookie_core_rejection(self):
        with self.db() as db:
            public=self.own(db);token,_=self.issue(db,scope=SCOPES[2]+' '+JOURNEY_LIFECYCLE_SCOPE)
            base=self.payload(db,public,'end')
        for field,value in (('owner',2),('action','delete'),('game',[]),('expected_revision',True),('session_token','fixture-1')):
            self.assertEqual(self.request(token['access_token'],public,{**base,field:value}).status_code,400)
        self.assertEqual(self.request('corvus-invalid',public,base).status_code,401)
        self.assertEqual(self.request(token['access_token'],public,base,HTTP_COOKIE='sessionid=synthetic').status_code,400)

    def test_final_revoke_check_rolls_back_completion_and_audits_denial(self):
        with self.db() as db:
            public=self.own(db);token,_=self.issue(db,scope=SCOPES[2]+' '+JOURNEY_LIFECYCLE_SCOPE)
            payload=self.payload(db,public,'end')
        real=service.authenticate
        def reject_final(*args,**kwargs):
            if kwargs.get('final'):raise TrackerError('invalid_token',status=401)
            return real(*args,**kwargs)
        with patch.object(service,'authenticate',side_effect=reject_final):
            self.assertEqual(self.request(token['access_token'],public,payload).status_code,401)
        with self.db() as db:
            row=db.execute(text('SELECT ended_at,lifetime_playtime_sec FROM sl_collection_sessions WHERE id=1')).one()
            self.assertEqual(tuple(row),(None,600))
            self.assertEqual(db.execute(select(s.audits.c.decision).where(s.audits.c.event=='journey_transition')).scalars().all(),['deny'])

    def test_scope_dependency_and_openapi_examples(self):
        with self.assertRaises(TrackerError):scopes(JOURNEY_LIFECYCLE_SCOPE)
        from jsonschema import Draft202012Validator
        from inspect import unwrap
        spec=json.loads(Path(views.__file__).with_name('openapi.json').read_text())
        with self.db() as db:
            public=self.own(db)
            for name,value in (('JourneyLifecycle',journeys.lifecycle(db,1,public)),
                               ('JourneyTransition',self.payload(db,public,'end')),
                               ('JourneyMetadata',unwrap(views.journey_manifest)(self.factory.get('/'),db,None))):
                Draft202012Validator({'$ref':'#/components/schemas/'+name,'components':spec['components']}).validate(value)

    def test_operator_registration_preserves_owners_and_existing_grants(self):
        from io import StringIO
        with self.db() as db:
            token,_=self.issue(db)
            db.execute(update(s.clients).values(scopes=' '.join((*SCOPES,BUILD_WRITE_SCOPE))))
        with patch('app.management.commands.manage_alfador_tracker.session',self.db):
            call_command('manage_alfador_tracker','allow-journey-lifecycle','--confirm-log-redaction',stdout=StringIO())
        with self.db() as db:
            policy=service.policy(db)
            self.assertEqual(policy['owners'],[1,2])
            self.assertIn(JOURNEY_LIFECYCLE_SCOPE,policy['scopes'])
            self.assertIn(BUILD_WRITE_SCOPE,policy['scopes'])
            self.assertNotIn(JOURNEY_LIFECYCLE_SCOPE,self.authenticated(db,token).scopes)
        with patch('app.management.commands.manage_alfador_tracker.session',self.db):
            call_command('manage_alfador_tracker','deny-journey-lifecycle',stdout=StringIO())
        with self.db() as db:
            policy=service.policy(db)
            self.assertEqual(policy['owners'],[1,2])
            self.assertIn(BUILD_WRITE_SCOPE,policy['scopes'])
            self.assertNotIn(JOURNEY_LIFECYCLE_SCOPE,policy['scopes'])
            self.assertEqual(self.authenticated(db,token).owner,1)
