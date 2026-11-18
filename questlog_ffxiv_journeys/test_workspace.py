"""Real canonical Journey integration on disposable SQLite tables, not a product preview."""
import json
import re
from types import SimpleNamespace
from unittest.mock import patch

from django.http import Http404
from django.test import SimpleTestCase, RequestFactory, override_settings
from sqlalchemy import text, event, select

from .tests import JourneyTests
from . import workspace as w, schema as s, service
from app.journeys import state as plan
from app.questlog_web import hub_access as hub


@override_settings(CACHES={'default':{'BACKEND':'django.core.cache.backends.locmem.LocMemCache'}})
class WorkspaceTests(SimpleTestCase):
    db = JourneyTests.db
    authorization = JourneyTests.authorization
    issue = JourneyTests.issue

    def setUp(self):
        JourneyTests.setUp(self)
        self.user = SimpleNamespace(id=1,username='Fixture Adventurer',display_name='Fixture Adventurer',
                                    email_verified=True,is_admin=True,is_banned=False,is_disabled=False)
        with self.db() as db:
            db.execute(text('CREATE TABLE web_journey_states (id INTEGER PRIMARY KEY, user_id INTEGER, game_key TEXT, '
                'source_type TEXT, source_id TEXT, current_goal TEXT, next_action TEXT, private_notes TEXT, '
                'share_current_goal INTEGER DEFAULT 0, share_next_action INTEGER DEFAULT 0, created_at INTEGER, '
                'updated_at INTEGER, current_objective_type TEXT, next_objective_type TEXT, objective_queue_json TEXT, '
                'completed_objectives_json TEXT, UNIQUE(source_type,source_id))'))
        # Only adapt SQL syntax in the disposable fixture. Production uses MySQL unchanged.
        @event.listens_for(self.engine, 'before_cursor_execute', retval=True)
        def sqlite_sql(connection,cursor,statement,parameters,context,many):
            statement = statement.replace(' FOR UPDATE','').replace('INSERT IGNORE','INSERT OR IGNORE')
            if 'ON DUPLICATE KEY UPDATE' in statement:
                statement = statement.replace('ON DUPLICATE KEY UPDATE','ON CONFLICT(source_type,source_id) DO UPDATE SET')
                statement = re.sub(r'VALUES\((\w+)\)',r'excluded.\1',statement)
            return statement,parameters
        for target in ('journey_state_table_available','journey_plan_columns_available'):
            self.enterContext(patch.object(plan,target,return_value=True))
        self.enterContext(patch.object(w,'get_db_session',self.db))
        self.enterContext(patch('app.questlog_web.helpers.get_web_user',return_value=self.user))
        self.enterContext(patch.object(w,'allowed',return_value=True))

    def create(self, **data):
        with self.db() as db:
            result=w.create_canonical(db,1,{'name':'Across Eorzea',**data},now=self.now)
            w.prepare_extension(db,1,w.owned(db,1,result['token']),now=self.now)
        self.token=result['token']
        return result

    def current(self):
        with self.db() as db:
            return w.payload(db,w.owned(db,1,self.token),self.now)

    def test_creation_is_canonical_private_and_no_er_equipment(self):
        result=self.create(current_goal='Explore',next_action='Plan tomorrow')
        with self.db() as db:
            row=w.owned(db,1,self.token)
            self.assertEqual((row['game'],row['game_mode']),('ffxiv','online'))
            self.assertEqual(db.execute(text('SELECT is_public FROM sl_collection_sessions WHERE id=:id'),{'id':row['id']}).scalar(),0)
            self.assertEqual(w.extension(db,row)['source_id'],result['session_id'])
        state=self.current()
        self.assertEqual(state['planning']['current_goal'],'Explore')
        self.assertIsNone(state['context']['job'])
        self.assertFalse(state['source_enrolled'])

    def test_owner_isolation_and_unknown_are_not_zero(self):
        self.create()
        with self.db() as db,self.assertRaises(Http404):
            w.owned(db,2,self.token)
        self.assertIsNone(self.current()['watchlist_count'])

    def test_timer_pause_end_reopen_preserves_existing_history(self):
        self.create()
        with self.db() as db:
            w.control_owned(db,1,self.token,'start',now=self.now)
            w.control_owned(db,1,self.token,'pause',now=self.now+45)
            row=w.owned(db,1,self.token)
            self.assertEqual(row['lifetime_playtime_sec'],45)
            w.control_owned(db,1,self.token,'end',now=self.now+50)
            w.control_owned(db,1,self.token,'reopen',now=self.now+60)
            row=w.owned(db,1,self.token)
            self.assertIsNone(row['ended_at'])
            self.assertEqual(row['lifetime_playtime_sec'],45)

    def test_snapshot_is_private_and_bound_to_exact_source(self):
        self.create()
        response=w.snapshot(RequestFactory().get(w.API+self.token+'/state/'),self.token)
        self.assertEqual(response.status_code,200)
        value=json.loads(response.content)
        self.assertEqual(value['source_id'],self.current()['source_id'])
        self.assertEqual(value['source_revision'],1)
        self.assertIn('private',response['Cache-Control'])
        self.assertIn('no-store',response['Cache-Control'])

    def test_plan_revision_conflict_keeps_draft_and_original(self):
        self.create(current_goal='Original')
        request=RequestFactory().post(w.ROOT+self.token+'/',{'action':'save_plan','planning_revision':'stale',
            'current_goal':'Unsaved draft'})
        request._dont_enforce_csrf_checks=True
        with patch.object(w,'render',side_effect=lambda request,name,context,status=200: __import__('django.http',fromlist=['JsonResponse']).JsonResponse({'draft':dict(context['draft'])},status=status)):
            response=w.page(request,self.token)
        self.assertEqual(response.status_code,409)
        self.assertIn(b'Unsaved draft',response.content)
        self.assertEqual(self.current()['planning']['current_goal'],'Original')

    def test_optional_tracker_schema_is_not_required_for_website(self):
        self.create()
        with patch.object(w,'extension',return_value=None):
            self.assertFalse(self.current()['source_enrolled'])
            self.assertTrue(self.current()['planning']['available'])

    def test_unlink_remains_available_with_ingestion_disabled(self):
        self.create()
        with self.db() as db:
            row=w.extension(db,w.owned(db,1,self.token))
            db.execute(s.policy.update().values(enabled=False))
            result=service.unlink(db,1,row['id'],row['revision'],now=self.now)
        self.assertFalse(result['linked'])

    def test_hub_catalog_and_direct_routes_are_restricted_not_other_ffxiv_tools(self):
        policy=hub._default_policy()
        self.assertEqual(hub.effective_access_mode('ffxiv','journeys',policy=policy),hub.ACCESS_VIP_STAFF)
        self.assertEqual(hub.effective_access_mode('ffxiv','home',policy=policy),hub.ACCESS_PUBLIC)
        for path in (w.ROOT,w.API+self.token+'/state/' if hasattr(self,'token') else w.API+'x/state/','/ffxiv/journeys/'):
            self.assertIn(('ffxiv','journeys'),hub.resolve_request_hub_access_targets(RequestFactory().get(path)))
        row=next(item for item in hub.access_catalog_for_admin(policy=policy) if item['key']=='ffxiv')
        self.assertIn('journeys',[page['key'] for page in row['pages']])

    def test_shared_aliases_classify_stored_game_before_access(self):
        self.create()
        for path in ('/soulslike/runs/'+self.token+'/', '/api/soulslike/session/'+self.token+'/end/'):
            with patch.object(hub,'get_db_session',self.db),patch.object(hub,'hub_user_allowed',return_value=False),patch.object(hub,'load_hub_access_policy',return_value=hub._default_policy()):
                request=RequestFactory().get(path,HTTP_ACCEPT='application/json')
                response=hub.HubAccessMiddleware(lambda r:None).process_view(request,lambda r:None,(),{'token':self.token})
                self.assertEqual(response.status_code,403)

    def test_reject_foreign_game_features(self):
        for values in ({'is_public':True},{'is_hardcore':True},{'build_id':1},{'items':[1]}):
            with self.subTest(values=values),self.db() as db,self.assertRaises(ValueError):
                w.create_canonical(db,1,{'name':'Test',**values},now=self.now)

    def test_ended_canonical_journey_cannot_be_restarted_by_old_tracker(self):
        from app.alfador_tracker.protocol import TrackerError
        self.create()
        with self.db() as db:
            row=w.extension(db,w.owned(db,1,self.token))
            db.execute(s.journeys.update().where(s.journeys.c.id==row['id']).values(grant_id=self.principal.grant))
            w.control_owned(db,1,self.token,'end',now=self.now)
        with self.db() as db,self.assertRaises(TrackerError) as failure:
            service.control(db,self.principal,row['id'],{'action':'start','generation':'b'*32,
                'expected_revision':2,'operation_id':str(__import__('uuid').uuid4())},now=self.now)
        self.assertEqual(failure.exception.code,'journey_completed')

    def test_native_character_review_returns_to_canonical_workspace(self):
        from . import views
        claim={'name':'A character Journey','character_label':'Fixture character',
               'character_commitment':'a'*64,'journey_id':None}
        with self.db() as db:
            link=service.begin_link(db,self.principal,claim,now=self.now)
        request=RequestFactory().post('/alfador-tracker/ffxiv/links/'+link['id']+'/',
            'decision=approve&confirm_character=yes',content_type='application/x-www-form-urlencoded')
        request._dont_enforce_csrf_checks=True
        with patch.object(views,'session',self.db),patch.object(views,'get_web_user',return_value=self.user):
            response=views.browser(request,link_id=link['id'])
        self.assertEqual(response.status_code,302)
        self.assertTrue(response['Location'].startswith(w.ROOT))
        token=response['Location'][len(w.ROOT):].strip('/')
        with self.db() as db:
            self.assertEqual(w.owned(db,1,token)['game'],'ffxiv')
