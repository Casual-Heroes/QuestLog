"""Recent activity is staff-only, bounded and not a live presence claim."""
from contextlib import contextmanager
import json
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace
from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase,RequestFactory,override_settings
from sqlalchemy import create_engine,text
from sqlalchemy.orm import Session
from app.admin_operations import member_activity as activity,views_admin as views


@override_settings(CACHES={'default':{'BACKEND':'django.core.cache.backends.locmem.LocMemCache','LOCATION':'staff-activity-tests'}})
class MemberActivityTests(SimpleTestCase):
    def setUp(self):
        cache.clear();self.engine=create_engine('sqlite://')
        self.addCleanup(self.engine.dispose);self.addCleanup(cache.clear)
        with self.engine.begin() as db:
            db.execute(text('CREATE TABLE web_users (id INTEGER PRIMARY KEY,username TEXT,display_name TEXT,is_banned INTEGER,is_disabled INTEGER)'))
            db.execute(text('CREATE TABLE web_page_views (user_id INTEGER,section TEXT,path TEXT,created_at INTEGER)'))
            db.execute(text("INSERT INTO web_users VALUES (1,'member','<script>not markup</script>',0,0),(2,'banned','Banned',1,0),(3,'disabled','Disabled',0,1),(4,'old','Old',0,0)"))
            for user,when,section,path in ((1,950,'soulslike','/soulslike/'),(1,990,'home','/'),
                    (2,990,'home','/'),(3,990,'home','/'),(4,699,'home','/'),
                    (4,1001,'home','/'),(None,990,'home','/'),(4,990,'interaction','/interaction/action')):
                db.execute(text('INSERT INTO web_page_views VALUES (:user,:section,:path,:when)'),
                    {'user':user,'section':section,'path':path,'when':when})

    @contextmanager
    def session(self):
        with Session(self.engine) as db:yield db

    def snapshot(self):
        with patch.object(activity,'get_db_session',self.session),patch.object(activity,'time',SimpleNamespace(time=lambda:1000)):
            return activity.snapshot()

    def test_unique_recent_enabled_members_only_and_minimal_details(self):
        result=self.snapshot()
        self.assertEqual(result['active_members'],1)
        self.assertEqual(result['members'],[{'id':1,'username':'member','display_name':'<script>not markup</script>','last_seen':990}])
        self.assertEqual(result['window_seconds'],300)
        self.assertNotIn('ip',result);self.assertNotIn('ip_hash',result['members'][0])
        self.assertNotIn('/soulslike/',json.dumps(result))

    def test_empty_is_zero_but_database_failure_is_unavailable(self):
        with self.engine.begin() as db:db.execute(text('DELETE FROM web_page_views'))
        self.assertEqual(self.snapshot()['active_members'],0)
        cache.clear()
        with patch.object(activity,'get_db_session',side_effect=RuntimeError('private SQL diagnostics')):
            response=self.request(SimpleNamespace(id=1,is_admin=True,is_mod=False,is_banned=False))
        self.assertEqual(response.status_code,503)
        self.assertEqual(json.loads(response.content),{'available':False,'error':'member_activity_unavailable'})
        self.assertNotIn('private',response.content.decode())

    def test_short_shared_cache_avoids_requery(self):
        expected=self.snapshot()
        with patch.object(activity,'get_db_session',side_effect=AssertionError('unnecessary query')):
            self.assertEqual(activity.snapshot(),expected)

    def test_list_bounded_while_total_counts_every_member(self):
        with self.engine.begin() as db:
            for number in range(10,70):
                db.execute(text('INSERT INTO web_users VALUES (:id,:name,NULL,0,0)'),{'id':number,'name':str(number)})
                db.execute(text("INSERT INTO web_page_views VALUES (:id,'home','/',990)"),{'id':number})
        result=self.snapshot()
        self.assertEqual(result['active_members'],61)
        self.assertEqual(len(result['members']),50);self.assertTrue(result['truncated'])

    def request(self,user,method='get'):
        request=getattr(RequestFactory(),method)('/api/admin/member-activity/',HTTP_ACCEPT='application/json')
        with patch('app.questlog_web.helpers.get_web_user',return_value=user):
            return views.api_admin_member_activity(request)

    def test_staff_only_even_if_snapshot_is_cached_and_responses_are_private(self):
        self.snapshot()
        for user,status in ((None,401),(SimpleNamespace(id=2,username='member',is_admin=False,is_mod=False,is_banned=False),403)):
            response=self.request(user)
            self.assertEqual(response.status_code,status)
            self.assertIn('no-store',response['Cache-Control'])
            self.assertNotIn('members',json.loads(response.content))
        for admin,mod in ((True,False),(False,True)):
            user=SimpleNamespace(id=1,is_admin=admin,is_mod=mod,is_banned=False)
            response=self.request(user)
            self.assertEqual(response.status_code,200)
            self.assertIn('private',response['Cache-Control'])
            self.assertEqual(self.request(user,'post').status_code,405)

    def test_frontend_text_rendering_retry_and_visibility_refresh(self):
        node=shutil.which('node')
        if not node:self.skipTest('Node required for DOM harness')
        path=Path('app/admin_operations/templates/questlog_web/admin.html')
        code=path.read_text().split('let memberActivityTimer = null;',1)[1].split('async function loadStats()',1)[0]
        code='let memberActivityTimer = null;'+code
        harness=r'''
const vm=require('vm'), assert=require('assert');
let handlers={},calls=0,timers=[],fail=false;
const elements={};
for(const id of ['activeMembersList','activeMembersStatus','statActiveMembers']) elements[id]={textContent:'',children:[],replaceChildren(){this.children=[]},appendChild(child){this.children.push(child)}};
const sandbox={AbortController,Date,console,document:{hidden:false,getElementById:id=>elements[id],createElement:()=>({textContent:''}),addEventListener:(name,fn)=>handlers[name]=fn},
setTimeout:(fn,ms)=>{timers.push({fn,ms});return timers.length},clearTimeout:()=>{},fetch:async()=>{calls++;if(fail)throw Error('unavailable');return {ok:true,json:async()=>({available:true,active_members:1,members:[{display_name:'<img onerror=bad()>',username:'player',last_seen:990}],observed_at:1000,truncated:false})}}};
vm.createContext(sandbox);vm.runInContext(CODE,sandbox);
(async()=>{await sandbox.loadMemberActivity();assert.equal(elements.statActiveMembers.textContent,1);assert(elements.activeMembersList.children[0].textContent.includes('<img onerror=bad()>'));assert(timers.some(v=>v.ms===30000));fail=true;await sandbox.loadMemberActivity();assert.equal(elements.statActiveMembers.textContent,'—');assert.equal(elements.activeMembersList.children.length,0);const before=calls;sandbox.document.hidden=true;await sandbox.loadMemberActivity();assert.equal(calls,before);sandbox.document.hidden=false;fail=false;handlers.visibilitychange();await new Promise(resolve=>setImmediate(resolve));assert.equal(calls,before+1);assert.equal(elements.statActiveMembers.textContent,1)})().catch(e=>{console.error(e);process.exitCode=1});
'''.replace('CODE',json.dumps(code))
        reply=subprocess.run([node,'-e',harness],capture_output=True,text=True,timeout=10)
        self.assertEqual(reply.returncode,0,reply.stderr)
