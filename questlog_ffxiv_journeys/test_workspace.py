"""Real canonical Journey integration on disposable SQLite tables, not a product preview."""
import json
import re
import sqlite3
from contextlib import closing
from hashlib import sha256
from io import StringIO
from uuid import uuid4
from types import SimpleNamespace
from urllib.parse import urlencode
from unittest.mock import patch

from django.core.cache import cache
from django.http import Http404
from django.core.management import CommandError, call_command
from django.test import Client, SimpleTestCase, RequestFactory, override_settings
from django.urls import resolve
from jsonschema import Draft202012Validator
from sqlalchemy import text, event, select

from .tests import JourneyTests
from . import progress, workspace as w, schema as s, service, sharing, views, wire
from app.ffxiv.models import WebFfxivCharacter, WebFfxivClear, WebFfxivTriadCard
from app.journeys import state as plan
from app.questlog_web import hub_access as hub


@override_settings(CACHES={'default':{'BACKEND':'django.core.cache.backends.locmem.LocMemCache'}})
class WorkspaceTests(SimpleTestCase):
    db = JourneyTests.db
    authorization = JourneyTests.authorization
    issue = JourneyTests.issue

    def setUp(self):
        # The inherited workspace fixtures share demo account IDs. Reset only
        # their local cache so prior test cases cannot exhaust a rate limit.
        cache.clear()
        self.addCleanup(cache.clear)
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

    def test_owner_refresh_isolates_history_and_checks_ownership(self):
        self.create()
        route = w.API + self.token + '/state/'

        def read(view):
            request = RequestFactory().get(route, {'view': view})
            response = w.snapshot(request, self.token)
            self.assertEqual(response.status_code, 200)
            self.assertIn('no-store', response['Cache-Control'])
            return json.loads(response.content)

        with patch.object(service, 'goal_projection', wraps=service.goal_projection) as history:
            live = read('live')
            history.assert_not_called()
            self.assertNotIn('goals', live)
            details = read('goals')
            history.assert_called_once()
            full = read('')
        self.assertEqual(details['goals'], full['goals'])
        self.assertEqual(details['goal_revision'], live['goal_revision'])
        self.assertEqual(details['source_id'], live['source_id'])
        self.assertNotIn('context', details)
        self.assertNotIn('grant_id', live)
        for view in ('live', 'goals'):
            with patch.object(w, 'allowed', return_value=False):
                self.assertEqual(w.snapshot(RequestFactory().get(route, {'view': view}), self.token).status_code, 403)
            with patch.object(self.user, 'id', 2), self.assertRaises(Http404):
                read(view)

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

    def test_existing_journey_recovers_on_new_tracker_grant_with_the_original_character_proof(self):
        created = self.create(current_goal='Explore', next_action='Keep the same Journey')
        claim = {**self.claim, 'character_label': 'Fixture character'}
        with self.db() as db:
            source = w.extension(db, w.owned(db, 1, self.token))
            claim['journey_id'] = source['id']
            old_link = service.begin_link(db, self.principal, claim, now=self.now)
            service.review(db, 1, old_link['id'], 'approve', now=self.now)
            service.unlink(db, 1, source['id'], source['revision'] + 1, now=self.now)
            old_grant = db.execute(select(service.a.grants).where(
                service.a.grants.c.id == self.principal.grant)).mappings().one()
            issued, _ = self.issue(db, installation=old_grant['installation_id'], scope=self.scopes)
            active = service.auth.authenticate(db, issued['access_token'], service.ENROLLMENT_SCOPE,
                                               '1.0.15', '1', now=self.now)
            self.assertNotEqual(active.grant, self.principal.grant)
            soulslike_before = dict(db.execute(text('SELECT * FROM sl_collection_sessions WHERE id=1')).mappings().one())

        client = Client(enforce_csrf_checks=True)
        headers = {'HTTP_AUTHORIZATION': 'Bearer ' + issued['access_token'],
                   'HTTP_X_APP_VERSION': '1.0.100', 'HTTP_X_QUESTLOG_PROTOCOL': '1'}
        route = service.ROOT + 'links/'
        review_route = '/alfador-tracker/ffxiv/links/'
        with (patch('app.alfador_tracker.views.session', self.db),
              patch.object(views, 'session', self.db),
              patch.object(service.time, 'time', return_value=self.now),
              patch.object(hub, 'load_hub_access_policy', return_value=hub._default_policy()),
              patch.object(views, 'get_web_user', return_value=self.user)):
            listing = client.get(service.ROOT + 'journeys/', secure=True, **headers)
            self.assertEqual(listing.status_code, 200, listing.content)
            self.assertFalse(listing.json()['results'][0]['linked'])
            prior = client.get(f"{route}{old_link['id']}/", secure=True, **headers)
            self.assertEqual(prior.status_code, 404)
            wrong = client.post(route, data=json.dumps({**claim, 'character_commitment': 'f'*64}),
                                content_type='application/json', secure=True, **headers)
            self.assertEqual(wrong.status_code, 409)
            self.assertEqual(wrong.json()['error'], 'existing_character_link_preserved')
            pending = client.post(route, data=json.dumps(claim), content_type='application/json',
                                  secure=True, **headers)
            self.assertEqual(pending.status_code, 200, pending.content)
            link = pending.json()
            browser_url = review_route + link['id'] + '/'
            browser_client = Client(enforce_csrf_checks=True)
            self.assertEqual(browser_client.get(browser_url, secure=True).status_code, 200)
            csrf_token = browser_client.cookies['csrftoken'].value
            browser_headers = {'HTTP_X_CSRFTOKEN': csrf_token,
                               'HTTP_REFERER': 'https://testserver' + browser_url}
            def approve(data):
                return browser_client.post(browser_url, urlencode(data),
                                   content_type='application/x-www-form-urlencoded',
                                   secure=True, **browser_headers)

            unconfirmed = approve({'decision': 'approve'})
            self.assertEqual(unconfirmed.status_code, 400)
            approval = {'decision': 'approve', 'confirm_character': 'yes'}
            approved = approve(approval)
            self.assertEqual(approved.status_code, 302, approved.content)
            self.assertEqual(approved['Location'], w.ROOT + self.token + '/')
            receipt = client.get(f"{route}{link['id']}/", secure=True, **headers)
            self.assertEqual(receipt.status_code, 200, receipt.content)
            self.assertEqual(receipt.json()['status'], 'approved')
            self.assertEqual(receipt.json()['journey_id'], claim['journey_id'])
            replay = approve(approval)
            self.assertEqual(replay.status_code, 409)
            self.assertEqual(self.current()['planning']['current_goal'], 'Explore')
        with self.db() as db:
            saved = w.owned(db, 1, self.token)
            tracked = w.extension(db, saved)
            self.assertEqual(tracked['source_id'], created['session_id'])
            self.assertEqual(tracked['grant_id'], active.grant)
            self.assertEqual(tracked['character_commitment'], claim['character_commitment'])
            self.assertEqual(db.execute(select(s.journeys.c.id)).scalars().all(), [claim['journey_id']])
            self.assertEqual(dict(db.execute(text('SELECT * FROM sl_collection_sessions WHERE id=1')).mappings().one()),
                             soulslike_before)

    def test_native_quest_write_and_browser_read_share_linked_journey_without_ai(self):
        self.create(current_goal='Explore')
        with self.db() as db:
            source = w.extension(db, w.owned(db, 1, self.token))
            binding = service.begin_link(db, self.principal, {
                'name': 'Across Eorzea', 'character_label': 'Fixture character',
                'character_commitment': self.claim['character_commitment'], 'journey_id': source['id']}, now=self.now)
            approved = service.review(db, 1, binding['id'], 'approve', now=self.now)
            self.assertEqual(approved['journey_id'], source['id'])
            started = service.control(db, self.principal, source['id'], {
                'action': 'start', 'generation': self.generation,
                'expected_revision': source['revision'] + 1, 'operation_id': str(uuid4())}, now=self.now)
            observed = service.event(db, self.principal, source['id'], {
                'expected_revision': started['revision'], 'operation_id': str(uuid4()),
                'event': {'kind': 'context', 'generation': self.generation, 'sequence': 1,
                          'observed_at': self.now, 'life': 'alive',
                          'context': dict(job_id=35, level=92, synced_level=90, territory_id=1,
                                          duty_id=None, world_id=1)}}, now=self.now)
            canonical_before = dict(w.owned(db, 1, self.token))
            soulslike_before = dict(db.execute(text('SELECT * FROM sl_collection_sessions WHERE id=1')).mappings().one())

        self.revision = observed['revision']
        body = JourneyTests.quest_sample(self)
        client = Client(enforce_csrf_checks=True)
        route = service.ROOT + f"journeys/{source['id']}/quest-journal/"
        self.assertIs(resolve(route).func, views.quest_journal)
        headers = {'HTTP_AUTHORIZATION': 'Bearer ' + self.issued['access_token'],
                   'HTTP_X_APP_VERSION': '1.0.91', 'HTTP_X_QUESTLOG_PROTOCOL': '1'}
        with (patch('app.alfador_tracker.views.session', self.db),
              patch.object(service.time, 'time', return_value=self.now),
              patch.object(hub, 'load_hub_access_policy', return_value=hub._default_policy()),
              patch('app.questlog_web.helpers.get_web_user', return_value=None)):
            for discovery in ('manifest/', 'openapi/'):
                self.assertEqual(client.get(service.ROOT + discovery, secure=True).status_code, 200)
            # Desktop 1.0.96 and 1.0.97 compare the entire discovery document.
            discovery = client.get(service.ROOT + 'openapi/', secure=True).json()
            pinned_json = json.dumps(discovery, sort_keys=True, separators=(',', ':')).encode()
            self.assertEqual(sha256(pinned_json).hexdigest(),
                             '2522d0d8ae878177525dcbbb4a74c04eba05234ec56bd437b117d30342be05bf')
            anonymous = client.get(route, secure=True)
            self.assertEqual(anonymous.status_code, 401)
            self.assertEqual(anonymous.json()['error'], 'invalid_token')
            written = client.post(route, data=json.dumps(body), content_type='application/json', secure=True, **headers)
            self.assertEqual(written.status_code, 200, written.content)
            self.assertEqual(written['Cache-Control'], 'no-store')
            native = client.get(route, secure=True, **headers).json()
            self.assertEqual(client.get(w.API+self.token+'/state/', secure=True).json()['code'],
                             'hub_access_required')
            self.assertEqual(client.get('/alfador-tracker/ffxiv/links/'+binding['id']+'/', secure=True).status_code,
                             302)
        snapshot = w.snapshot(RequestFactory().get(w.API+self.token+'/state/'), self.token)
        Draft202012Validator({**wire.document(), '$ref': '#/components/schemas/QuestObservation'}).validate(body)
        Draft202012Validator({**wire.document(), '$ref': '#/components/schemas/QuestJournal'}).validate(native)
        browser = json.loads(snapshot.content)
        self.assertEqual(native['normal'], [{'work_id': 5061, 'step': 1, 'title': 'Molting Season'}])
        quest_path = '/ffxiv/quests/70597/'
        self.assertEqual(browser['quest_journal']['normal'], [{**native['normal'][0], 'url': quest_path}])
        with (patch.object(hub, 'load_hub_access_policy', return_value=hub._default_policy()),
              override_settings(SESSION_ENGINE='django.contrib.sessions.backends.signed_cookies')):
            page = Client().get(w.ROOT + self.token + '/', secure=True)
            self.assertContains(page, f'href="{quest_path}">Molting Season</a>')
            self.assertContains(Client().get(quest_path, secure=True), 'Molting Season')
            with patch('app.ffxiv.quest_catalog.existing_quest_ids', return_value=set()):
                unlinked = Client().get(w.ROOT + self.token + '/', secure=True)
                self.assertContains(unlinked, 'Molting Season')
                self.assertNotContains(unlinked, f'href="{quest_path}"')
        self.assertEqual(browser['source_revision'], native['revision'])
        self.assertEqual(browser['planning']['current_goal'], 'Explore')
        with self.db() as db:
            self.assertEqual(dict(w.owned(db, 1, self.token)), canonical_before)
            self.assertEqual(dict(db.execute(text('SELECT * FROM sl_collection_sessions WHERE id=1')).mappings().one()),
                             soulslike_before)
            expired = w.payload(db, w.owned(db, 1, self.token), self.now + 11)
            self.assertTrue(expired['source_refreshing'])
            self.assertTrue(expired['journal_refreshing'])
            self.assertFalse(expired['source_connected'])
            self.assertFalse(expired['clock']['running'])
            self.assertEqual(expired['context']['job'], None)
            self.assertEqual(expired['quest_journal']['normal'], [])
            long_gap = w.payload(db, w.owned(db, 1, self.token), self.now + 18)
            self.assertFalse(long_gap['source_refreshing'])
            self.assertFalse(long_gap['journal_refreshing'])
            self.assertEqual(long_gap['clock']['seconds'], expired['clock']['seconds'])
            w.control_owned(db, 1, self.token, 'pause', now=self.now + 11)
            paused = w.payload(db, w.owned(db, 1, self.token), self.now + 11)
            self.assertFalse(paused['source_refreshing'])
            self.assertFalse(paused['journal_refreshing'])
            self.assertEqual(paused['clock']['seconds'], expired['clock']['seconds'])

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

    def _linked_plan_journey(self):
        self.create(current_goal='Initial objective', next_action='Next objective')
        with self.db() as db:
            row = w.owned(db, 1, self.token)
            source = w.extension(db, row)
            requested = service.begin_link(db, self.principal, {
                **self.claim, 'journey_id': source['id'],
            }, now=self.now)
            service.review(db, 1, requested['id'], 'approve', now=self.now)
        return source['id']

    def _share_action(self, action='publish_journey', *, show_watchlist=False):
        request = RequestFactory().post(w.ROOT + self.token + '/', {
            'action': action, 'include_watchlist': 'yes' if show_watchlist else '',
        })
        request._dont_enforce_csrf_checks = True
        return w.page(request, self.token)

    def _public_path(self):
        with self.db() as db:
            row = w.owned(db, 1, self.token)
            return w.ROOT + self.token + '/' if row['is_public'] else None

    def test_share_schema_install_is_additive_and_repeatable(self):
        from app.ffxiv.management.commands import ensure_ffxiv_journey_sharing

        result = self.create()
        with patch.object(ensure_ffxiv_journey_sharing, 'get_db_session', self.db):
            call_command('ensure_ffxiv_journey_sharing', preflight=True, stdout=StringIO())
            with self.assertRaises(CommandError):
                call_command('ensure_ffxiv_journey_sharing', check=True, stdout=StringIO())
            for _ in range(2):
                call_command('ensure_ffxiv_journey_sharing', stdout=StringIO())
            call_command('ensure_ffxiv_journey_sharing', check=True, stdout=StringIO())
        self.assertIsNone(self._public_path())
        with self.db() as db:
            self.assertEqual(w.owned(db, 1, self.token)['id'], result['session_id'])

    def test_publish_uses_canonical_url_and_only_private_view_has_invite(self):
        self.create()
        sharing.metadata.create_all(self.engine)
        path = w.ROOT + self.token + '/'
        client = Client(enforce_csrf_checks=True)
        with (patch.object(sharing, 'get_db_session', self.db),
              patch.object(hub, 'load_hub_access_policy', return_value=hub._default_policy())):
            self.assertEqual(client.post(path, {'action': 'make_private'}, secure=True).status_code, 403)
            self.assertIsNone(self._public_path())
            self._share_action('create_invite')
            with self.db() as db:
                invite = sharing.owner_share(db, w.owned(db, 1, self.token))['invite_path']
            with patch('app.questlog_web.helpers.get_web_user', return_value=None), patch.object(sharing, 'get_web_user', return_value=None):
                denied = client.get(path, secure=True, follow=True)
                self.assertEqual(denied.status_code, 404, denied.headers)
                self.assertContains(client.get(invite, secure=True), 'View only')
            with patch('app.questlog_web.helpers.get_web_user', return_value=SimpleNamespace(id=2)):
                with self.assertRaises(Http404):
                    self._share_action()
            self.assertEqual(self._share_action().status_code, 302)
            self.assertEqual(self._public_path(), path)
            with patch('app.questlog_web.helpers.get_web_user', return_value=None), patch.object(sharing, 'get_web_user', return_value=None):
                self.assertContains(client.get(path, secure=True), 'View only')
                self.assertEqual(client.get(invite, secure=True).status_code, 404)
            self.assertEqual(self._share_action('make_private').status_code, 302)
            with patch('app.questlog_web.helpers.get_web_user', return_value=None):
                self.assertEqual(client.get(path, secure=True, follow=True).status_code, 404)
            self.assertIsNone(self._public_path())

    def test_save_and_publish_uses_existing_plan_revision_and_works_without_invite_schema(self):
        self.create(current_goal='Before')
        revision = self.current()['planning_revision']
        path = w.ROOT + self.token + '/'
        def save(expected):
            request = RequestFactory().post(path, {'action': 'save_and_publish',
                'planning_revision': expected, 'current_goal': 'After'})
            request._dont_enforce_csrf_checks = True
            return w.page(request, self.token)

        self.assertEqual(save('stale').status_code, 409)
        self.assertIsNone(self._public_path())
        self.assertEqual(save(revision).status_code, 302)
        self.assertEqual(self._public_path(), path)
        self.assertEqual(self.current()['planning']['current_goal'], 'After')

    def test_save_and_sharing_controls_follow_the_watchlist(self):
        self.create(current_goal='Explore')
        path = w.ROOT + self.token + '/'
        for public in (False, True):
            with self.subTest(public=public):
                if public:
                    self.assertEqual(self._share_action().status_code, 302)
                response = w.page(RequestFactory().get(path), self.token)
                self.assertEqual(response.status_code, 200)
                html = response.content.decode()
                content, footer = html.split('id="journey-settings"', 1)
                self.assertIn('id="journey-settings-heading">Journey Settings</h2>', footer)
                self.assertIn('id="watchlist"', content)
                self.assertIn('id="xiv-plan-form" method="post" data-plan-form', content)
                self.assertNotIn('id="share"', content)
                self.assertIn('value="save_plan">Save plan</button>', content)
                self.assertNotIn('value="save_and_publish"', content)
                self.assertNotIn('value="make_private"', content)
                self.assertIn('id="share"', footer)
                self.assertRegex(footer, r'<button form="xiv-plan-form" [^>]+value="save_plan"')
                if public:
                    self.assertIn('id="xiv-copy-link"', footer)
                    self.assertIn('value="make_private"', footer)
                else:
                    self.assertRegex(footer, r'<button form="xiv-plan-form" [^>]+value="save_and_publish"')

    def test_character_and_progress_sharing_is_owner_bound_and_opt_in(self):
        self.create()
        progress.metadata.create_all(self.engine)
        sharing.metadata.create_all(self.engine)
        for model in (WebFfxivCharacter, WebFfxivClear, WebFfxivTriadCard):
            model.__table__.create(self.engine)
        with self.db() as db:
            for character_id, owner, name in ((10, 1, 'Journey Character'), (11, 1, 'Second Character'),
                                              (12, 2, 'Different Owner')):
                db.add(WebFfxivCharacter(id=character_id, user_id=owner, lodestone_id=str(character_id + 100),
                                         character_name=name, world='Halicarnassus', datacenter='Dynamis',
                                         free_company='Fixture FC', sync_status='ok', mount_count=1,
                                         mounts_json='["Owned Chocobo"]',
                                         minion_count=1, minions_json='["Owned Minion"]',
                                         jobs_json='[{"name":"Weaver","role":"Crafter","level":91}]',
                                         created_at=self.now, updated_at=self.now))
            db.add(WebFfxivClear(id=1, user_id=1, content_key='ucob', cleared_at=self.now))
            db.add(WebFfxivClear(id=2, user_id=2, content_key='uwu', cleared_at=self.now))
            db.add(WebFfxivTriadCard(id=1, user_id=1, card_id=2, notes='Private tracker note', obtained_at=self.now))

        path = w.ROOT + self.token + '/'
        client = Client()
        viewer = SimpleNamespace(id=2, username='Viewer', display_name='Viewer')

        def save(revision, chosen, **values):
            request = RequestFactory().post(path, {'action': 'save_progress_settings', 'progress_revision': revision,
                                                    'progress_character': chosen, **values})
            request._dont_enforce_csrf_checks = True
            return w.page(request, self.token)

        def shared_response(query=''):
            with patch('app.questlog_web.helpers.get_web_user', return_value=viewer):
                return client.get(path + query, secure=True)

        with (closing(sqlite3.connect(':memory:')) as catalog,
              patch.object(hub, 'load_hub_access_policy', return_value=hub._default_policy())):
            catalog.row_factory = sqlite3.Row
            catalog.execute('CREATE TABLE collectibles (id INTEGER, name TEXT, search_name TEXT, category TEXT, payload TEXT)')
            catalog.executemany('INSERT INTO collectibles VALUES (?, ?, ?, ?, ?)', [
                (1, 'Owned Chocobo', 'owned chocobo', 'mounts', '{"icon":"https://v2.xivapi.com/owned.png"}'),
                (2, 'Missing Chocobo', 'missing chocobo', 'mounts', '{}'),
                (1, 'Owned Minion', 'owned minion', 'minions', '{"icon":"https://v2.xivapi.com/owned-minion.png"}'),
                (2, 'New Minion', 'new minion', 'minions', '{}'),
                (1, 'Fixture Hairstyle', 'fixture hairstyle', 'hairstyles', '{}'),
                (2, 'Fixture Card', 'fixture card', 'cards', '{"icon":"https://v2.xivapi.com/card.png"}'),
            ])
            with patch.object(progress.collection_catalog, 'open_catalog', side_effect=lambda: catalog):
                self.assertEqual(save('0', '12').status_code, 400)
                self.assertEqual(save('0', '10').status_code, 302)
                self.assertEqual(self._share_action().status_code, 302)
                unshared = shared_response()
                self.assertNotContains(unshared, 'Journey Character')
                self.assertNotContains(unshared, 'https://v2.xivapi.com/owned.png')
                owner = client.get(path, secure=True)
                self.assertContains(owner, 'Journey Character')
                self.assertContains(owner, 'Missing Chocobo')
                self.assertContains(owner, 'Weaver')
                self.assertContains(owner, 'Journey Collections', count=1)
                self.assertNotContains(owner, 'More collections')
                self.assertNotContains(owner, 'Fixture Card')
                self.assertContains(client.get(path + '?collection=cards', secure=True), 'Fixture Card')
                self.assertContains(owner, 'The Unending Coil of Bahamut')
                self.assertContains(owner, 'journey-deep-dungeons.webp')
                self.assertContains(owner, 'https://v2.xivapi.com/owned.png')
                minion_query = '?collection_fragment=1&collection=minions'
                minion_before = client.get(path + minion_query, secure=True)
                self.assertContains(minion_before, 'https://v2.xivapi.com/owned-minion.png')
                self.assertNotContains(minion_before, 'Owned Chocobo')
                self.assertContains(minion_before, 'Missing · 1')
                fragment_query = '?collection_fragment=1&collection=hairstyles'
                before = client.get(path + fragment_query, secure=True)
                self.assertContains(before, 'Fixture Hairstyle')
                self.assertContains(before, 'ownership has not been verified')
                self.assertNotContains(before, 'Missing · 1')
                self.assertNotContains(before, 'xiv-plan-form')
                self.assertIn('private', before['Cache-Control'])
                self.assertIn('no-store', before['Cache-Control'])
                self.assertEqual(client.get(path + fragment_query, secure=True,
                                            HTTP_IF_NONE_MATCH=before['ETag']).status_code, 304)
                self.assertEqual([entry['name'] for entry in owner.context['journey_progress']['minions']['missing']],
                                 ['New Minion'])
                with self.db() as db:
                    character = db.get(WebFfxivCharacter, 10)
                    character.minions_json = '["Owned Minion", "New Minion"]'
                    character.minion_count = 2
                minions = client.get(path, secure=True).context['journey_progress']['minions']
                self.assertEqual([entry['name'] for entry in minions['owned']], ['Owned Minion', 'New Minion'])
                self.assertEqual(minions['missing'], [])
                after = client.get(path + minion_query, secure=True, HTTP_IF_NONE_MATCH=minion_before['ETag'])
                self.assertContains(after, 'Collected · 2')
                self.assertNotEqual(minion_before['ETag'], after['ETag'])
                estate = {'estate_world': 'Halicarnassus', 'estate_district': 'Mist',
                          'estate_ward': '7', 'estate_plot': '12'}
                flags = {'share_character': 'yes', 'share_collections': 'yes', 'share_activity': 'yes'}
                self.assertEqual(save('1', '10', **flags, **estate).status_code, 302)
                shared = shared_response()
                self.assertEqual(shared.context['web_user'].id, 2)
                for value in ('Journey Character', 'Weaver', 'Missing Chocobo',
                              'https://v2.xivapi.com/owned.png',
                              'The Unending Coil of Bahamut'):
                    self.assertContains(shared, value)
                for value in ('Second Character', 'Different Owner', 'Private tracker note',
                              'Personal estate', 'name="progress_character"', 'Owned Minion', 'New Minion'):
                    self.assertNotContains(shared, value)
                self.assertNotContains(shared_response(fragment_query), 'Fixture Hairstyle')
                self.assertNotContains(shared_response(minion_query), 'Owned Minion')
                self.assertContains(shared_response('?collection=cards'), 'https://v2.xivapi.com/card.png')
                self.assertEqual(save('2', '10', **flags, **estate, share_estate='yes',
                                      share_expanded_collections='yes').status_code, 302)
                self.assertContains(shared_response(), 'Ward 7 · Plot 12')
                self.assertContains(shared_response(fragment_query), 'Fixture Hairstyle')
                self.assertContains(shared_response(minion_query), 'Owned Minion')
                self.assertEqual(save('3', '11', **flags, **estate, share_estate='yes',
                                      share_expanded_collections='yes').status_code, 302)
                self.assertNotContains(shared_response(), 'Second Character')
                self.assertNotContains(shared_response(), 'Personal estate')
                self.assertNotContains(shared_response(fragment_query), 'Fixture Hairstyle')
                self.assertEqual(save('3', '10', **flags).status_code, 409)
                self.assertEqual(save('4', '11', share_character='yes').status_code, 302)
                self.assertEqual(self._share_action('make_private').status_code, 302)
                self.assertEqual(shared_response().status_code, 404)
                self.assertEqual(self._share_action('create_invite').status_code, 302)
                with self.db() as db:
                    invite_path = sharing.owner_share(db, w.owned(db, 1, self.token))['invite_path']
                with (patch.object(sharing, 'get_db_session', self.db),
                      patch.object(sharing, 'get_web_user', return_value=None)):
                    invited = client.get(invite_path, secure=True)
                    self.assertContains(invited, 'Second Character')
                    self.assertNotContains(invited, 'Missing Chocobo')
                    self.assertNotContains(invited, 'Fixture Card')
                    self.assertEqual(self._share_action('revoke_invite').status_code, 302)
                    self.assertEqual(client.get(invite_path, secure=True).status_code, 404)

    def test_triad_tracker_toggle_updates_journey_collection_fragment(self):
        self.create()
        progress.metadata.create_all(self.engine)
        WebFfxivTriadCard.__table__.create(self.engine)
        client = Client()
        path = w.ROOT + self.token + '/?collection_fragment=1&collection=cards'
        with (closing(sqlite3.connect(':memory:')) as catalog,
              patch('app.ffxiv.views_ffxiv_triad.get_db_session', self.db),
              patch('app.ffxiv.views_ffxiv_triad.get_web_user', return_value=self.user),
              patch.object(progress.collection_catalog, 'open_catalog', side_effect=lambda: catalog),
              patch.object(hub, 'load_hub_access_policy', return_value=hub._default_policy())):
            catalog.row_factory = sqlite3.Row
            catalog.execute('CREATE TABLE collectibles (id INTEGER, name TEXT, category TEXT, payload TEXT)')
            catalog.execute("INSERT INTO collectibles VALUES (1, 'Dodo', 'cards', '{}')")

            def read_counts(response, owned, missing):
                html = response.content.decode()
                self.assertContains(response, f'Collected · {owned}')
                self.assertContains(response, f'Missing · {missing}')
                self.assertEqual(html.count('/ffxiv/collections/cards/1/'), 1)
                return re.search(r'data-collection-disclosure="(triad-\w+)"[^>]*>(?:(?!</details>).)*Dodo',
                                 html, re.DOTALL)[1]

            initial = client.get(path, secure=True)
            self.assertEqual(read_counts(initial, 0, 1), 'triad-missing')
            toggle = '/api/ffxiv/triad/toggle/'
            command = {'card_id': 1}
            response = client.post(toggle, command, content_type='application/json', secure=True)
            self.assertEqual(response.json(), {'owned': True, 'card_id': 1})
            collected = client.get(path, secure=True, HTTP_IF_NONE_MATCH=initial['ETag'])
            self.assertEqual(read_counts(collected, 1, 0), 'triad-owned')
            response = client.post(toggle, command, content_type='application/json', secure=True)
            self.assertEqual(response.json(), {'owned': False, 'card_id': 1})
            self.assertEqual(read_counts(client.get(path, secure=True), 0, 1), 'triad-missing')

    def test_public_journey_uses_individual_objective_permissions_and_recorded_totals(self):
        self.create(current_goal='Completed shared objective', next_action='Current shared objective')
        path = w.ROOT + self.token + '/'

        def edit(action, **fields):
            request = RequestFactory().post(path, {
                'action': action, 'planning_revision': self.current()['planning_revision'], **fields,
            })
            request._dont_enforce_csrf_checks = True
            self.assertEqual(w.page(request, self.token).status_code, 302)

        edit('save_and_publish', current_goal='Completed shared objective', next_action='Current shared objective',
             share_current_goal='yes', share_next_action='yes', private_notes='Private note fixture')
        edit('complete_current')
        edit('add', new_objective_title='Private up next')
        edit('add', new_objective_title='Shared queued objective', share_new_objective='yes')
        edit('add', new_objective_title='Private queued objective')
        queued_id = self.current()['planning']['quest_queue'][0]['id']
        with self.db() as db:
            db.execute(text('UPDATE sl_collection_sessions SET death_count=4, lifetime_playtime_sec=5400, '
                            'ended_at=:end WHERE session_token=:token'), {'end': self.now, 'token': self.token})

        def visitor():
            with patch('app.questlog_web.helpers.get_web_user', return_value=SimpleNamespace(
                id=2, username='Other Viewer', display_name='Other Viewer',
            )):
                return w.page(RequestFactory().get(path), self.token)

        response = visitor()
        for expected in ('Journey overview', 'Completed</span>', '1h 30m', 'Personal deaths',
                         'Current shared objective', 'Completed shared objective', 'Shared queued objective'):
            self.assertContains(response, expected)
        self.assertContains(response, '<strong>4</strong>', html=True)
        for private in ('Private note fixture', 'Private up next', 'Private queued objective', 'Make Private',
                        'xiv-plan-form', 'xiv-journey-data'):
            self.assertNotContains(response, private)
        stale = self.current()['planning_revision']
        edit('set_visibility', objective_id=queued_id, is_public='no')
        self.assertNotContains(visitor(), 'Shared queued objective')
        request = RequestFactory().post(path, {'action': 'set_visibility', 'planning_revision': stale,
                                               'objective_id': queued_id, 'is_public': 'yes'})
        request._dont_enforce_csrf_checks = True
        self.assertEqual(w.page(request, self.token).status_code, 409)
        self.assertNotContains(visitor(), 'Shared queued objective')

    def test_public_view_filters_payload_and_respects_watchlist_choice_and_tracker_state(self):
        identity = self._linked_plan_journey()
        sharing.metadata.create_all(self.engine)
        self.journey = identity
        self.sequence = 0
        for name in ('call', 'mutate', 'observe', 'snapshot', 'rows'):
            setattr(self, name, getattr(JourneyTests, name).__get__(self))
        private_note = 'Owner note never displayed'
        with self.db() as db:
            row = w.owned(db, 1, self.token)
            self.revision = w.extension(db, row)['revision']
            w.apply_plan(db, row, 'save_plan', {
                'current_goal': 'Private Objective Fixture', 'private_notes': private_note,
            })
        self.mutate(service.control, {'action': 'start', 'generation': self.generation})
        self.observe('context', context={'job_id': 35, 'level': 92, 'synced_level': 90,
            'territory_id': 1, 'world_id': 1, 'duty_id': 10}, life='alive')
        self.observe('duty_started', duty_id=10)
        self.observe('player_died')
        self.observe('duty_completed', duty_id=10)
        self.snapshot(self.rows(51, current=7))
        self.snapshot([{'achievement_id': 99, 'current': 99, 'target': 100, 'completed': False}], complete=False)
        self.mutate(service.select_goals, {'achievement_ids': [1]})
        with self.db() as db:
            db.execute(s.catalog.insert(), [
                {'achievement_id': i, 'name': name, 'release': 'test', 'source_digest': '1' * 64}
                for i, name in ((1, 'Public Pin Fixture'), (51, 'Watchlist Search Fixture'), (99, 'Partial Import Fixture'))
            ])
        self._share_action()
        path = self._public_path()
        client = Client()
        with (patch.object(sharing, 'get_db_session', self.db),
              patch.object(hub, 'load_hub_access_policy', return_value=hub._default_policy()),
              patch('app.questlog_web.helpers.get_web_user', return_value=None),
              patch.object(sharing.time, 'time', return_value=self.now)):
            response = client.get(path, secure=True)
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, 'Public Pin Fixture')
            self.assertContains(response, 'Recent duty completions')
            self.assertContains(response, 'Personal death reported')
            duty_name = sharing.labels.label('ContentFinderCondition', 10)
            self.assertEqual(response.context['completed_duties'][0]['title'],
                             f'Completed {duty_name}' if duty_name else 'Duty completed')
            self.assertEqual(response.context['duty_groups']['Dungeons'][0]['count'], 1)
            self.assertNotContains(response, 'Duty started')
            self.assertContains(response, 'Current import')
            self.assertNotContains(response, 'Watchlist Search Fixture')
            self.assertNotContains(response, 'id="watchlist"')
            for private in (private_note, 'Private Objective Fixture', 'Synthetic Character',
                            identity, self.principal.grant, 'xiv-journey-data', w.API + self.token + '/state/'):
                # The shared page does not render the owner workspace or bootstrap payload.
                self.assertNotContains(response, private)
            self.assertIn('no-store', response.headers['Cache-Control'])
            self.assertEqual(response.headers['X-Robots-Tag'], 'noindex')
            self.assertIn(client.post(path, secure=True).status_code, (403, 302))
        self._share_action(show_watchlist=True)
        with (patch.object(sharing, 'get_db_session', self.db),
              patch.object(hub, 'load_hub_access_policy', return_value=hub._default_policy()),
              patch('app.questlog_web.helpers.get_web_user', return_value=SimpleNamespace(
                  id=2, username='Other Viewer', display_name='Other Viewer',
              )),
              patch.object(sharing.time, 'time', return_value=self.now + 11)):
            first = client.get(path, secure=True)
            self.assertEqual(first.context['web_user'].id, 2)
            self.assertContains(first, 'Last saved')
            self.assertContains(first, 'Next page')
            self.assertNotContains(first, 'Watchlist Search Fixture')
            self.assertNotContains(client.get(path, {'page': 1}, secure=True), 'Partial Import Fixture')
            self.assertContains(client.get(path, {'page': 1}, secure=True), 'Watchlist Search Fixture')
            self.assertContains(client.get(path, {'q': 'watchlist search'}, secure=True), 'Watchlist Search Fixture')
            self.assertNotContains(client.get(path, {'q': '%'}, secure=True), 'Watchlist Search Fixture')
            with self.db() as db:
                db.execute(s.policy.update().values(enabled=False))
            unavailable = client.get(path, secure=True)
            self.assertContains(unavailable, 'No complete watchlist is available')
            self.assertNotContains(unavailable, 'Public Pin Fixture')
            self.assertNotContains(unavailable, 'Watchlist Search Fixture')
            self.assertNotContains(unavailable, 'Personal death reported')

    def test_public_scope_rejects_repurposed_and_archived_canonical_rows(self):
        self.create()
        sharing.metadata.create_all(self.engine)
        self._share_action()
        path = self._public_path()
        with self.db() as db:
            changes = (("game='elden_ring'", "game='ffxiv'"), ('is_archived=2', 'is_archived=0'),
                       ("session_token='new-canonical-token'", None))
            for mutation, restore in changes:
                db.execute(text(f'UPDATE sl_collection_sessions SET {mutation} WHERE session_token=:token'),
                           {'token': self.token})
                self.assertIsNone(sharing.canonical_row(db, token=self.token))
                if restore:
                    db.execute(text(f'UPDATE sl_collection_sessions SET {restore} WHERE session_token=:token'),
                               {'token': self.token})

    def _native_plan_request(self, journey_id, suffix='plan/', payload=None, access=None):
        request_path = service.ROOT + 'journeys/' + journey_id + '/' + suffix
        headers = {
            'HTTP_AUTHORIZATION': 'Bearer ' + (access or self.issued['access_token']),
            'HTTP_X_APP_VERSION': '1.0.15',
            'HTTP_X_QUESTLOG_PROTOCOL': '1',
        }
        factory = RequestFactory()
        request = (factory.get(request_path, **headers) if payload is None else
                   factory.post(request_path, json.dumps(payload), content_type='application/json', **headers))
        route = resolve(request_path)
        with patch('app.alfador_tracker.views.session', self.db):
            response = route.func(request, **route.kwargs)
        return response, json.loads(response.content)

    def test_native_manual_plan_shares_browser_revision_and_reconciles_response_loss(self):
        identity = self._linked_plan_journey()
        response, native = self._native_plan_request(identity)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Cache-Control'], 'no-store')
        source_before = self.current()
        self.assertEqual(native['planning_revision'], source_before['planning_revision'])
        mutation = {
            'action': 'save_plan', 'operation_id': str(uuid4()),
            'expected_planning_revision': native['planning_revision'],
            'character_commitment': self.claim['character_commitment'],
            'current_goal': 'From Desktop', 'next_action': 'Check it online',
            'private_notes': 'A private fixture note',
        }
        response, saved = self._native_plan_request(identity, payload=mutation)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('private_notes', saved)
        updated = self.current()
        self.assertEqual(updated['planning']['private_notes'], mutation['private_notes'])
        self.assertEqual(updated['planning_revision'], saved['applied_planning_revision'])
        self.assertEqual(updated['source_revision'], source_before['source_revision'])
        with self.db() as db:
            source_revision = service.owned(db, 1, identity)['revision']
            receipt = db.execute(select(s.receipts.c.payload).where(
                s.receipts.c.operation_id == mutation['operation_id'],
            )).scalar_one()
            self.assertNotIn(mutation['private_notes'], receipt)
            db.execute(s.journeys.update().where(s.journeys.c.id == identity).values(revision=source_revision + 1))

        request = RequestFactory().post(w.ROOT + self.token + '/', {
            'action': 'queue', 'planning_revision': updated['planning_revision'],
            'new_objective_title': 'Queued from the site',
        })
        request._dont_enforce_csrf_checks = True
        self.assertEqual(w.page(request, self.token).status_code, 302)
        response, latest = self._native_plan_request(identity)
        self.assertEqual(response.status_code, 200)
        queued = latest['planning']['quest_queue'][0]
        self.assertEqual(queued['title'], 'Queued from the site')
        self.assertNotEqual(latest['planning_revision'], saved['applied_planning_revision'])
        self.assertEqual(self._native_plan_request(identity, payload=mutation)[1], saved)
        receipt_route = 'operations/' + mutation['operation_id'] + '/'
        self.assertEqual(self._native_plan_request(identity, receipt_route)[1], saved)
        changed = {**mutation, 'current_goal': 'Changed on retry'}
        response, conflict = self._native_plan_request(identity, payload=changed)
        self.assertEqual((response.status_code, conflict['error']), (409, 'idempotency_conflict'))
        response, stale = self._native_plan_request(identity, payload={**changed, 'operation_id': str(uuid4())})
        self.assertEqual((response.status_code, stale['error']), (409, 'planning_revision_conflict'))
        self.assertEqual(stale['planning_revision'], latest['planning_revision'])
        self.assertEqual(self.current()['planning']['current_goal'], 'From Desktop')
        self.assertEqual(self.current()['planning']['quest_queue'][0]['id'], queued['id'])
        self.assertEqual(self.current()['source_revision'], source_revision + 1)

        contract = wire.document()
        for schema, value in [('Plan', latest), ('PlanRequest', mutation),
                              ('OperationResult', saved), ('PlanConflict', stale)]:
            Draft202012Validator({**contract, '$ref': '#/components/schemas/' + schema}).validate(value)

    def test_native_plan_and_moments_reject_foreign_device_character_and_revoked_grant(self):
        from app.alfador_tracker import schema as auth_schema

        identity = self._linked_plan_journey()
        _, current = self._native_plan_request(identity)
        with self.db() as db:
            device, _ = self.issue(db, owner=1, scope=self.scopes)
            foreign, _ = self.issue(db, owner=2, scope=self.scopes)
        self.assertEqual(self._native_plan_request(identity, access=foreign['access_token'])[0].status_code, 404)
        self.assertEqual(self._native_plan_request(identity, access=device['access_token'])[0].status_code, 409)
        response, result = self._native_plan_request(identity, payload={
            'action': 'complete_current', 'operation_id': str(uuid4()),
            'expected_planning_revision': current['planning_revision'],
            'character_commitment': 'b' * 64,
        })
        self.assertEqual((response.status_code, result['error']), (409, 'character_binding_changed'))
        with self.db() as db:
            db.execute(s.receipts.insert().values(
                journey_id=identity, operation_id=str(uuid4()), digest='a' * 64, created_at=self.now,
                payload='{"event":{"kind":"duty_completed","private_fixture":"excluded"}}',
            ))
        with self.db() as db:
            ordinary = [
                {'event': {'kind': 'context'}} if i % 2 == 0 else {'kind': 'quest_journal'}
                for i in range(35)
            ]
            ordinary.append({'kind': 'manual_plan', 'metadata': {'kind': 'duty_completed'}})
            db.execute(s.receipts.insert(), [
                {'journey_id': identity, 'operation_id': str(uuid4()), 'digest': 'b' * 64,
                 'created_at': self.now + i + 1, 'payload': json.dumps(payload)}
                for i, payload in enumerate(ordinary)
            ])
        response, moments = self._native_plan_request(identity, 'moments/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(moments['results'], self.current()['timeline'])
        self.assertEqual(moments['results'], [{'title': 'Duty completed', 'recorded_at': self.now}])
        Draft202012Validator({**wire.document(), '$ref': '#/components/schemas/Moments'}).validate(moments)
        self.assertEqual(self._native_plan_request(identity, 'moments/', payload={})[0].status_code, 405)
        with self.db() as db:
            db.execute(auth_schema.grants.update().where(
                auth_schema.grants.c.id == self.principal.grant,
            ).values(revoked_at=self.now))
        self.assertEqual(self._native_plan_request(identity)[0].status_code, 401)
        self.assertEqual(self._native_plan_request(identity, 'moments/')[0].status_code, 401)
