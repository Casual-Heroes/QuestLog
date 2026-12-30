"""Isolated approval, alert and browser-boundary tests. No received file is run."""
from contextlib import contextmanager
import json
from urllib.parse import urlsplit
from django.urls import resolve
from sqlalchemy import column, table
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace
from unittest.mock import patch
from django.test import SimpleTestCase,RequestFactory,Client
from sqlalchemy import create_engine,select,text,update,func
from sqlalchemy.orm import Session
from app.fluxer_guild.models import WebFluxerWebhookConfig
from . import store as s,views,worker,transport


class ReviewTests(SimpleTestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://')
        s.metadata.create_all(self.engine);WebFluxerWebhookConfig.__table__.create(self.engine)
        self.addCleanup(self.engine.dispose)
        self.user=SimpleNamespace(id=1,username='owner',is_admin=True,is_mod=False,is_banned=False,is_disabled=False)
        self.site=SimpleNamespace(is_authenticated=True,is_superuser=True)
        with self.db() as db:
            db.execute(s.policy.insert().values(id='handoffs',enabled=True,owner_ids='[1]',generation='',position=0))
            db.execute(text('CREATE TABLE fluxer_pending_broadcasts (guild_id INTEGER,channel_id INTEGER,payload TEXT,created_at INTEGER)'))
        self.event={'event':'handoff_review_required','path':'from-desktop/candidate.zip','sha256':'a'*64,
            'bytes':123,'status':'unreviewed','execution_authorized':False,'at_utc':'2026-11-14T12:00:00Z'}

    @contextmanager
    def db(self):
        with Session(self.engine) as db:
            try:yield db;db.commit()
            except Exception:db.rollback();raise

    def arrived(self):
        with self.db() as db:return s.arrival(db,self.event,1000)[0]

    def decide(self,row,action,**extra):
        data={'action':action,'expected_revision':row['revision'],'sha256':row['sha256'],**extra}
        with self.db() as db:return s.decision(db,1,row['id'],data,1000)

    def ready(self):
        row=self.arrived()
        return self.decide(row,'prepare',plan={'summary':'Reviewed public release','target':'server_b','action':'install',
            'command':'Use the reviewed release promoter with the exact archive SHA.'})

    def test_arrival_creates_pending_record_not_permission(self):
        row=self.arrived();self.assertEqual(row['status'],'pending_review');self.assertIsNone(row['approved_by'])
        self.assertEqual(s.public(row)['execution_status'],'not_reported')

    def test_duplicate_delivery_is_idempotent(self):
        a=self.arrived();b=self.arrived();self.assertEqual(a['id'],b['id'])
        with self.db() as db:self.assertEqual(len(db.execute(select(s.events)).all()),1)

    def test_received_instructions_and_owner_overrides_rejected(self):
        for field,value in (('command','restart all services'),('owner_id',1),('url','https://evil.invalid')):
            with self.subTest(field=field),self.db() as db,self.assertRaises(s.Rejected):s.arrival(db,{**self.event,field:value})

    def test_path_traversal_controls_and_bad_hash_rejected(self):
        for path in ('../x','/etc/passwd','x/./y','a/@everyone','a\nb','x\\y'):
            with self.subTest(path=path),self.db() as db,self.assertRaises(s.Rejected):s.arrival(db,{**self.event,'path':path})
        with self.db() as db,self.assertRaises(s.Rejected):s.arrival(db,{**self.event,'sha256':'not-a-hash'})

    def test_file_cannot_request_execution(self):
        with self.db() as db,self.assertRaises(s.Rejected):s.arrival(db,{**self.event,'execution_authorized':True})

    def test_prepare_is_not_approval(self):
        row=self.ready();self.assertEqual(row['status'],'ready');self.assertIsNone(row['approval_expires_at'])

    def test_cannot_approve_before_review(self):
        with self.assertRaises(s.Rejected):self.decide(self.arrived(),'approve',plan_digest=None)

    def test_hash_revision_and_plan_digest_bound(self):
        row=self.ready()
        for overrides in ({'sha256':'b'*64},{'expected_revision':1},{'plan_digest':'0'*64}):
            with self.subTest(overrides=overrides),self.db() as db,self.assertRaises(s.Rejected) as caught:
                s.decision(db,1,row['id'],{'action':'approve','sha256':row['sha256'],'expected_revision':row['revision'],
                    'plan_digest':row['plan_digest'],**overrides},1000)
            self.assertEqual(caught.exception.status,409)

    def test_approval_has_owner_and_bounded_expiry_but_never_executes(self):
        row=self.ready();result=self.decide(row,'approve',plan_digest=row['plan_digest'])
        self.assertEqual((result['status'],result['approved_by'],result['approval_expires_at']),('approved',1,4600))
        self.assertEqual(result['execution_status'],'not_reported')
        with self.db() as db:
            raw=db.execute(select(s.reviews).where(s.reviews.c.id==row['id'])).mappings().one()
            self.assertEqual(s.public(raw,4600)['status'],'expired')

    def test_non_owner_cannot_approve(self):
        row=self.ready()
        with self.db() as db,self.assertRaises(s.Rejected) as caught:
            s.decision(db,2,row['id'],{'action':'approve','sha256':row['sha256'],'expected_revision':row['revision'],'plan_digest':row['plan_digest']})
        self.assertEqual(caught.exception.status,403)

    def test_edit_revokes_prior_approval_and_writes_append_only_events(self):
        row=self.ready();row=self.decide(row,'approve',plan_digest=row['plan_digest'])
        changed=self.decide(row,'prepare',plan={'summary':'New review','target':'server_a','action':'review_only','command':'Read only.'})
        self.assertEqual(changed['status'],'ready');self.assertIsNone(changed['approved_by']);self.assertNotEqual(changed['plan_digest'],row['plan_digest'])
        with self.db() as db:self.assertEqual(len(db.execute(select(s.events)).all()),4)

    def test_replaced_file_supersedes_previous_approval(self):
        row=self.ready();self.decide(row,'approve',plan_digest=row['plan_digest'])
        with self.db() as db:
            fresh,new=s.arrival(db,{**self.event,'sha256':'b'*64},1001)
            old=db.execute(select(s.reviews).where(s.reviews.c.id==row['id'])).mappings().one()
            self.assertEqual(old['status'],'superseded');self.assertIsNone(old['approval_expires_at']);self.assertTrue(new)
            self.assertEqual(fresh['status'],'pending_review')

    def test_reject_and_revoke_are_recorded_not_deleted(self):
        row=self.ready();row=self.decide(row,'approve',plan_digest=row['plan_digest'])
        row=self.decide(row,'revoke',plan_digest=row['plan_digest']);self.assertEqual(row['status'],'revoked')
        row=self.decide(row,'reject',plan_digest=row['plan_digest']);self.assertEqual(row['status'],'rejected')

    def http(self,view,method='get',data=None,user='owner',**kwargs):
        factory=RequestFactory();request=getattr(factory,method)('/api/admin/handoff-reviews/',
            data=(data or {}) if method=='get' else json.dumps(data) if data is not None else '',content_type='application/json',HTTP_ACCEPT='application/json')
        request.user=self.site
        user=self.user if user=='owner' else user
        with patch('app.questlog_web.helpers.get_web_user',return_value=user),patch.object(views,'session',self.db), \
                patch('app.questlog_web.observability.capture_request_event'):
            return view(request,**kwargs)

    def test_browser_read_private_and_get_cannot_decide(self):
        row=self.arrived();response=self.http(views.listing)
        self.assertEqual(response.status_code,200);self.assertIn('no-store',response['Cache-Control'])
        self.assertFalse(json.loads(response.content)['execution_supported'])
        self.assertEqual(self.http(views.change,identity=row['id']).status_code,405)

    def test_status_tabs_classify_without_changing_decisions(self):
        import time
        now=int(time.time())
        with self.db() as db:
            for index,state in enumerate(('pending_review','ready','needs_info','approved','acknowledged','rejected','revoked','superseded','approved','approved','receipt_recorded')):
                row,_=s.arrival(db,{**self.event,'path':'synthetic/'+str(index)+'.zip'},now)
                db.execute(update(s.reviews).where(s.reviews.c.id==row['id']).values(status=state,
                    approval_expires_at=now+1000 if index==3 else now-1 if index==8 else None))
        for view,count in (('pending',5),('approved',1),('completed',0),('acked',1),('rejected',3)):
            response=self.http(views.listing,data={'view':view})
            self.assertEqual(response.status_code,200,response.content)
            value=json.loads(response.content)
            self.assertEqual(value['total'],count);self.assertEqual(len(value['reviews']),count)
            self.assertEqual(value['counts'],{'pending':5,'approved':1,'completed':0,'acked':1,'rejected':3,'bridge':0,'stalled':0})
        with self.db() as db:
            self.assertEqual(db.execute(select(func.count()).select_from(s.events).where(s.events.c.action=='approve')).scalar_one(),0)

    def test_status_tabs_filter_before_pagination(self):
        with self.db() as db:
            for index in range(53):
                row,_=s.arrival(db,{**self.event,'path':'synthetic/'+str(index)+'.zip'},1000+index)
                db.execute(update(s.reviews).where(s.reviews.c.id==row['id']).values(status='acknowledged'))
            s.arrival(db,{**self.event,'path':'synthetic/pending.zip'},2000)
        value=json.loads(self.http(views.listing,data={'view':'acked','offset':'50'}).content)
        self.assertEqual(value['total'],53);self.assertEqual(len(value['reviews']),3)
        self.assertTrue(all(row['status']=='acknowledged' for row in value['reviews']))
        approved=json.loads(self.http(views.listing,data={'view':'approved'}).content)
        self.assertEqual(approved['total'],0);self.assertEqual(approved['reviews'],[])
        value=json.loads(self.http(views.listing,data={'view':'pending'}).content)
        self.assertEqual(value['total'],1);self.assertEqual(value['reviews'][0]['status'],'pending_review')

    def test_selected_link_opens_its_actual_status_tab(self):
        row=self.arrived()
        with self.db() as db:db.execute(update(s.reviews).where(s.reviews.c.id==row['id']).values(status='rejected'))
        value=json.loads(self.http(views.listing,data={'view':'pending','selected':row['id']}).content)
        self.assertEqual(value['view'],'rejected');self.assertEqual(value['reviews'][0]['id'],row['id'])

    def test_acknowledged_link_selects_acked_without_changing_the_owner_decision(self):
        row=self.arrived()
        with self.db() as db:db.execute(update(s.reviews).where(s.reviews.c.id==row['id']).values(status='acknowledged'))
        value=json.loads(self.http(views.listing,data={'view':'approved','selected':row['id']}).content)
        self.assertEqual(value['view'],'acked');self.assertEqual(value['reviews'][0]['id'],row['id'])
        self.assertEqual(value['reviews'][0]['status'],'acknowledged')
        self.assertEqual(value['counts']['approved'],0);self.assertEqual(value['counts']['acked'],1)
        with self.db() as db:
            self.assertEqual(db.execute(select(func.count()).select_from(s.events).where(s.events.c.action=='approve')).scalar_one(),0)

    def test_selected_request_is_first_and_stays_visible_on_repeated_refreshes(self):
        with self.db() as db:
            records=[s.arrival(db,{**self.event,'path':'synthetic/focus-'+str(i)+'.zip'},1000+i)[0] for i in range(55)]
        for chosen in (records[40], records[0]):
            for _ in range(2):
                value=json.loads(self.http(views.listing,data={'view':'pending','selected':chosen['id']}).content)
                self.assertEqual(value['reviews'][0]['id'],chosen['id'])
                self.assertEqual(value['selected_id'],chosen['id'])
                self.assertEqual(sum(row['id']==chosen['id'] for row in value['reviews']),1)

    def test_selected_metadata_link_identifies_its_primary_request(self):
        primary=self.arrived()
        with self.db() as db:
            sidecar,_=s.arrival(db,{**self.event,'path':self.event['path']+'.review.json'},1001)
        value=json.loads(self.http(views.listing,data={'view':'pending','selected':sidecar['id']}).content)
        self.assertEqual(value['selected_id'],primary['id'])
        self.assertEqual(value['reviews'][0]['id'],primary['id'])

    def test_status_filter_rejects_unknown_and_duplicate_values(self):
        self.assertEqual(self.http(views.listing,data={'view':'install'}).status_code,400)
        self.assertEqual(self.http(views.listing,data={'view':['pending','approved']}).status_code,400)

    def test_reviews_have_own_admin_panel_and_advanced_setup(self):
        from django.template.loader import get_template,render_to_string
        get_template('questlog_web/admin.html')
        source=Path('app/admin_operations/templates/questlog_web/admin.html').read_text()
        self.assertIn('id="tab-handoff-reviews"',source)
        self.assertIn('<option value="handoff-reviews">Handoff reviews</option>',source)
        self.assertIn('id="panel-handoff-reviews"',source)
        self.assertNotIn("partials/handoff_reviews.html",source[source.index('<div id="panel-broadcasts"'):source.index('<div id="panel-broadcasts"')+300])
        partial=render_to_string('questlog_web/partials/handoff_reviews.html')
        for name in ('pending','approved','completed','acked','rejected'):self.assertIn('id="handoff-tab-'+name+'"',partial)
        work=render_to_string('questlog_web/partials/work_approvals.html')
        self.assertNotIn('id="dispatcher-console"',partial)
        self.assertIn('id="tab-work-approvals"',source)
        self.assertIn('<option value="work-approvals">Work approvals</option>',source)
        self.assertIn('id="panel-work-approvals"',source)
        self.assertIn('Developer setup: connect a worker',work)
        self.assertIn('Advanced: manually assign development work',work)
        self.assertEqual((partial+work).count('id="dispatcher-console"'),1)
        self.assertEqual((partial+work).count('id="dispatcher-workers"'),1)
        for name in ('pending','approved','active','completed','rejected','attention','all'):
            self.assertIn('id="work-tab-'+name+'"',work)
        self.assertLess(work.index('id="dispatcher-tasks"'),work.index('id="dispatcher-workers"'))

    def test_unauthenticated_and_non_admin_denied(self):
        self.assertEqual(self.http(views.listing,user=None).status_code,401)
        self.site=SimpleNamespace(is_authenticated=True,is_superuser=False)
        self.assertEqual(self.http(views.listing).status_code,403)

    def test_disabled_and_unregistered_admin_denied(self):
        self.user.is_disabled=True;self.assertEqual(self.http(views.listing).status_code,403)
        self.user.is_disabled=False;self.user.id=2;self.assertEqual(self.http(views.listing).status_code,403)

    def test_csrf_enforced_for_browser_mutations(self):
        row=self.arrived()
        from django.middleware.csrf import CsrfViewMiddleware
        request=RequestFactory().post('/api/admin/handoff-reviews/'+row['id']+'/',
            data=json.dumps({'action':'approve'}),content_type='application/json',secure=True)
        response=CsrfViewMiddleware(lambda _request:None).process_view(request,views.change,[],{'identity':row['id']})
        self.assertEqual(response.status_code,403)

    def test_poll_uses_fixed_source_and_cursor_no_artifact_execution(self):
        source={'generation':'1:2','position':400,'lines':[json.dumps(self.event)]}
        with patch.object(worker,'session',self.db),patch.object(transport,'fetch',return_value=source) as fetch:
            self.assertEqual(worker.poll()['imported'],1);fetch.assert_called_once_with('',0)
            self.assertEqual(worker.poll()['imported'],0)
        with self.db() as db:self.assertEqual(db.execute(select(s.policy.c.position)).scalar_one(),400)

    def test_bad_source_metadata_is_counted_not_executed(self):
        source={'generation':'1:2','position':10,'lines':['{"command":"run"}','bad json']}
        with patch.object(worker,'session',self.db),patch.object(transport,'fetch',return_value=source):
            value=worker.poll();self.assertEqual(value['rejected_metadata_rows'],2)

    def configure(self,enabled=True):
        with self.db() as db:
            db.add(WebFluxerWebhookConfig(event_type='handoff_review',label='Handoff',is_enabled=enabled,
                guild_id='123',channel_id='456',created_at=1,updated_at=1))

    def test_notifications_opt_in_and_fluxer_enqueue_once_for_owner_decision(self):
        from questlog_dispatcher import state
        from . import execution
        row=self.arrived();self.configure(False)
        with patch.object(worker,'session',self.db):
            self.assertFalse(worker.notices()['configured'])
        with self.db() as db:
            db.query(WebFluxerWebhookConfig).update({'is_enabled':True})
            state.initialize(db)
            state.bump(db, 'dispatcher_policy', state.policy(db), enabled=True)
        with (patch.object(worker,'session',self.db), patch.object(worker.time,'time',return_value=1001),
              patch.object(execution,'pending_owner_reviews',return_value=[row])):
            worker.notices();worker.notices()
        with self.db() as db:
            rows=db.execute(select(table('fluxer_pending_broadcasts', column('payload')).c.payload)).all()
        self.assertEqual(len(rows),1)
        value=json.loads(rows[0][0])
        self.assertEqual(value['allowed_mentions'],{'parse':[]})
        target = urlsplit(value['url'])
        self.assertEqual((target.scheme, target.netloc), ('https', 'questlog.casual-heroes.com'))
        self.assertEqual((target.query, target.fragment), ('', ''))
        self.assertEqual(target.path, f"/elric/handoffs/{row['id']}/")
        match = resolve(target.path)
        self.assertEqual(match.url_name, 'alfador_web_handoff_review')
        self.assertEqual(str(match.kwargs['identity']), row['id'])
        self.assertNotIn('components',value)

    def test_missing_disabled_stale_and_unauthorized_notices(self):
        from questlog_dispatcher import state
        from . import execution
        row = self.arrived()
        self.configure()
        with (patch.object(worker, 'session', self.db),
              patch.object(worker.time, 'time', return_value=1001),
              patch.object(worker, 'send_discord') as send,
              patch.object(execution, 'pending_owner_reviews') as pending):
            self.assertEqual(worker.notices()['notices'], 0)
            with self.db() as db:
                state.initialize(db)
            self.assertEqual(worker.notices()['notices'], 0)
            pending.assert_not_called()
            with self.db() as db:
                state.bump(db, 'dispatcher_policy', state.policy(db), enabled=True)
            pending.return_value = [dict(row, revision=row['revision'] + 1)]
            self.assertEqual(worker.notices()['notices'], 0)
            pending.assert_called_once()
            self.assertEqual(pending.call_args.kwargs, {'owner': 1, 'since': 1001 - 86400})
            with self.db() as db:
                db.execute(update(s.policy).values(owner_ids='[2]'))
            with self.assertRaises(s.Rejected) as denied:
                worker.notices()
            self.assertEqual(denied.exception.status, 403)
            send.assert_not_called()
        with self.db() as db:
            self.assertEqual(db.scalar(select(s.reviews.c.notice_attempts)), 0)

    def test_information_does_not_enqueue_even_with_alerts_enabled(self):
        from questlog_dispatcher import state
        self.arrived()
        self.configure()
        with self.db() as db:
            state.initialize(db)
            state.bump(db, 'dispatcher_policy', state.policy(db), enabled=True)
        with patch.object(worker, 'session', self.db), patch.object(worker.time, 'time', return_value=1001):
            self.assertEqual(worker.notices()['notices'], 0)
        with self.db() as db:
            self.assertFalse(db.execute(select(table('fluxer_pending_broadcasts', column('payload')).c.payload)).all())

    def test_external_notification_never_includes_plan_or_private_full_path(self):
        row=self.arrived();value=worker.embed(row)
        payload=json.dumps(value)
        self.assertNotIn('candidate.zip',payload)
        self.assertEqual(value['fields'], [])
        self.assertNotIn(row['path'],payload)
        self.assertNotIn(row['sha256'],payload)
        self.assertNotIn('command',payload)

    def test_no_executor_or_shell_or_approval_get_in_ui(self):
        source=Path('app/questlog_web/static/questlog_web/handoff-reviews.20261114.js').read_text()
        self.assertNotIn('innerHTML',source);self.assertNotIn('eval(',source)
        self.assertIn("method: 'POST'",source);self.assertIn('expected_revision',source)
        self.assertIn('textContent',source);self.assertIn("credentials",Path('questlog_handoff_reviews/store.py').read_text())

    def test_actual_schema_constraints(self):
        with self.db() as db:self.assertTrue(s.ready(db))

    def test_credentials_not_stored_in_plans(self):
        row=self.arrived()
        for command in ('Authorization: Bearer synthetic-opaque-value','tool --token synthetic-opaque-value'):
            with self.subTest(command=command),self.assertRaises(s.Rejected):
                self.decide(row,'prepare',plan={'summary':'No credentials allowed','target':'server_b','action':'install','command':command})

    def test_file_arrival_can_never_add_permission_fields(self):
        with self.db() as db,self.assertRaises(s.Rejected):s.arrival(db,{**self.event,'approved_by':1})

    def test_paused_monitor_does_not_fetch_remote_queue(self):
        with self.db() as db:db.execute(update(s.policy).values(enabled=False))
        with patch.object(worker,'session',self.db),patch.object(transport,'fetch') as fetch:
            self.assertFalse(worker.poll()['enabled']);fetch.assert_not_called()

    def test_notification_disabled_does_not_send_http(self):
        self.arrived();self.configure(False)
        with patch.object(worker,'session',self.db),patch.object(worker,'send_discord') as send:
            worker.notices();send.assert_not_called()

    def test_discord_disallows_redirects_and_never_uses_environment_proxy(self):
        url='https://discord.com/api/webhooks/1/not-a-real-webhook'
        with patch('app.questlog_web.lfg_delivery.validate_community_webhook_url',return_value=True), \
                patch('requests.Session') as factory:
            client=factory.return_value.__enter__.return_value;client.post.return_value.status_code=204
            self.assertTrue(worker.send_discord(url,worker.embed(self.arrived())))
            self.assertIs(client.trust_env,False)
            self.assertIs(client.post.call_args.kwargs['allow_redirects'],False)
            self.assertEqual(client.post.call_args.kwargs['json']['allowed_mentions'],{'parse':[]})

    def test_sql_or_owner_override_in_decision_rejected(self):
        row=self.ready()
        self.assertEqual(self.http(views.change,'post',{'action':'approve','expected_revision':row['revision'],
            'sha256':row['sha256'],'plan_digest':row['plan_digest'],'owner_id':1},identity=row['id']).status_code,400)

    def test_browser_renders_literal_plan_and_posts_bound_approval(self):
        node=shutil.which('node')
        if not node:self.skipTest('Node required for isolated DOM harness')
        source=Path('app/questlog_web/static/questlog_web/handoff-reviews.20261114.js').read_text()
        harness=r'''
const vm=require('vm'),assert=require('assert');
class Element {
 constructor(){this.children=[];this.handlers={};this.value='';this.checked=false;this.textContent='';this.classList={contains:()=>false,add:()=>{},remove:()=>{}};}
 replaceChildren(){this.children=[];} appendChild(n){this.children.push(n);return n;}
 addEventListener(name,fn){this.handlers[name]=fn;} get selectedOptions(){return this.children.filter(n=>n.selected);}
}
const elements={},calls=[],timers=[];let approvals=0;
const row={id:'00000000-0000-0000-0000-000000000001',path:'from-desktop/candidate.zip',sha256:'a'.repeat(64),revision:2,status:'ready',plan_digest:'b'.repeat(64),plan:{summary:'<img src=x onerror=bad()>',command:'Literal review steps',target:'server_b',action:'install'}};
const sandbox={console,URLSearchParams,window:{location:{search:'?tab=broadcasts&handoff='+row.id}},confirm:()=>true,
document:{readyState:'complete',hidden:false,getElementById:id=>elements[id]||(elements[id]=new Element()),createElement:()=>new Element(),addEventListener:()=>{}},
MutationObserver:class{observe(){}},setTimeout:(fn,ms)=>{timers.push(ms);return timers.length;},clearTimeout:()=>{},
csrfFetch:async(url,opt)=>{calls.push({url,opt});let value;
if(opt.method==='POST'){approvals++;value={review:{...row,status:'approved'}};}
else if(url.includes('/handoff-reviews/')) value={reviews:[row],pending_count:1};
else if(url==='/api/admin/fluxer-webhooks/') value={configs:[]};
else value={guilds:[]};
return {ok:true,json:async()=>value};}};
vm.createContext(sandbox);vm.runInContext(CODE,sandbox);
(async()=>{await new Promise(r=>setImmediate(r));const card=elements['handoff-rows'].children[0];
assert(card.children.some(n=>n.textContent.includes('<img src=x onerror=bad()>')));
await card.children.find(n=>n.textContent==='Approve exact plan').handlers.click();
assert.equal(approvals,1);const post=calls.find(c=>c.opt.method==='POST');const body=JSON.parse(post.opt.body);
assert.equal(body.expected_revision,2);assert.equal(body.sha256,row.sha256);assert.equal(body.plan_digest,row.plan_digest);
assert.equal(body.action,'approve');assert(post.url.endsWith('/'+row.id+'/'));assert(timers.includes(30000));
assert(!calls.some(c=>c.url.includes('execute')||c.url.includes('shell')));
})().catch(e=>{console.error(e);process.exitCode=1});
'''.replace('CODE',json.dumps(source))
        result=subprocess.run([node,'-e',harness],capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)
