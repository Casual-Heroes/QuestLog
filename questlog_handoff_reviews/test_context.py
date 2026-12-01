"""Usable context without turning documents or receipt names into execution authority."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
from unittest.mock import patch
from django.test import SimpleTestCase
from sqlalchemy import select
from . import tests as fixture,context as c,store as s


def descriptor(sha):
    return {'schema':c.SCHEMA,'artifact_sha256':sha,'handoff_id':'synthetic-release','title':'Core update for review',
        'summary':'Adds the reviewed context feature.','publisher':'Server B / Core','recipients':['Server B operator'],
        'kind':'action_request','requested_action':'install','target':'server_b','install_location':'/srv/alfador-core',
        'changes':['Adds one reviewed component.'],'prerequisites':['Verified baseline.'],
        'restart_impact':'One operator-run Core restart.','rollback':'Restore the reviewed previous release.',
        'reported_status':'ready_for_review','related':[],'proposed_command':'Run the exact reviewed release promoter.'}


def envelope(data=None,text=None):
    raw=json.dumps(data,ensure_ascii=False) if data is not None else None
    return {'document':{'state':'available' if text is not None else 'not_text','text':text,
        'sha256':hashlib.sha256(text.encode()).hexdigest() if text is not None else None},
        'descriptor':{'state':'available','text':raw,'sha256':hashlib.sha256(raw.encode()).hexdigest()} if raw is not None else None}


class ContextTests(SimpleTestCase):
    setUp=fixture.ReviewTests.setUp
    db=fixture.ReviewTests.db
    arrived=fixture.ReviewTests.arrived
    decide=fixture.ReviewTests.decide

    def attach(self,data=None,text=None):
        if text is not None:self.event['sha256']=hashlib.sha256(text.encode()).hexdigest()
        row=self.arrived();data=descriptor(row['sha256']) if data is None else data
        value=c.interpret(row['sha256'],envelope(data,text))
        with self.db() as db:c.configure(db,True);c.save(db,row['id'],row['sha256'],value)
        with self.db() as db:return s.public(db.execute(select(s.reviews).where(s.reviews.c.id==row['id'])).mappings().one(),1000)

    def prepare(self,row):
        return self.decide(row,'prepare',plan={'summary':'I reviewed the change.','action':'install','target':'server_b',
            'command':'Run the exact reviewed release promoter.'})

    def test_complete_description_has_destination_and_is_hash_bound(self):
        data=descriptor('a'*64);value=c.interpret('a'*64,envelope(data))
        self.assertTrue(value['approval_ready']);self.assertEqual(value['description']['install_location'],'/srv/alfador-core')
        self.assertFalse(value['runtime_installation_verified'])

    def test_no_filename_inference_or_automatic_description(self):
        value=c.interpret('a'*64,envelope())
        self.assertFalse(value['approval_ready']);self.assertIsNone(value['description']);self.assertEqual(value['kind'],'unknown')

    def test_wrong_artifact_description_rejected(self):
        value=c.interpret('a'*64,envelope(descriptor('b'*64)))
        self.assertIsNone(value['description']);self.assertFalse(value['approval_ready'])

    def test_missing_target_or_command_blocks_approval(self):
        for key,value in (('target','none'),('proposed_command',''),('publisher',''),('install_location',''),('rollback','')):
            data=descriptor('a'*64);data[key]=value
            with self.subTest(key=key):self.assertFalse(c.interpret('a'*64,envelope(data))['approval_ready'])

    def test_actual_installed_receipt_schema_is_information_not_installer(self):
        text=json.dumps({'schema':'alfador.ffxiv.world-peer-installation.v1','role':'desktop','installed':True})
        value=c.interpret(hashlib.sha256(text.encode()).hexdigest(),envelope(text=text))
        self.assertEqual(value['kind'],'receipt');self.assertEqual(value['declared_publisher'],'Desktop')
        self.assertFalse(value['approval_ready']);self.assertFalse(value['runtime_installation_verified'])

    def test_receipt_cannot_be_relabelled_as_installable_by_sidecar(self):
        text=json.dumps({'schema':'alfador.ffxiv.world-peer-installation.v1','role':'addon','installed':True})
        sha=hashlib.sha256(text.encode()).hexdigest();value=c.interpret(sha,envelope(descriptor(sha),text))
        self.assertEqual(value['kind'],'receipt');self.assertFalse(value['approval_ready'])

    def test_document_hash_change_blocks_even_a_complete_description(self):
        value=envelope(descriptor('a'*64));value['document']['state']='changed'
        self.assertFalse(c.interpret('a'*64,value)['approval_ready'])
        with self.assertRaises(s.Rejected):c.interpret('a'*64,envelope(text='Different bytes'))

    def test_document_preview_is_literal_not_html(self):
        text='# Example\nFrom: Add-on developer\nTo: Core\n<script>bad()</script>'
        value=c.interpret(hashlib.sha256(text.encode()).hexdigest(),envelope(text=text))
        self.assertEqual(value['document_text'],text);self.assertEqual(value['declared_publisher'],'Add-on developer')
        self.assertEqual(value['document_title'],'Example');self.assertFalse(value['approval_ready'])

    def test_possible_credentials_withhold_document(self):
        text='password = "synthetic-not-a-real-password"'
        value=c.interpret(hashlib.sha256(text.encode()).hexdigest(),envelope(text=text))
        self.assertIsNone(value['document_text']);self.assertTrue(value['errors'])

    def test_source_can_not_add_approval_fields(self):
        value=descriptor('a'*64);value['approved']=True
        self.assertFalse(c.interpret('a'*64,envelope(value))['approval_ready'])

    def test_context_required_on_server_not_only_ui(self):
        row=self.arrived()
        with self.db() as db:c.configure(db,True)
        with self.assertRaises(s.Rejected) as caught:self.prepare(row)
        self.assertEqual(caught.exception.code,'complete_publisher_context_required')

    def test_context_bound_plan_approval_passes(self):
        row=self.prepare(self.attach());approved=self.decide(row,'approve',plan_digest=row['plan_digest'])
        self.assertEqual(approved['status'],'approved')

    def test_target_action_and_command_cannot_silently_differ(self):
        row=self.attach()
        with self.assertRaises(s.Rejected):self.decide(row,'prepare',plan={'summary':'Review','target':'server_a',
            'action':'install','command':'Different destination'})

    def test_metadata_change_invalidates_prepared_plan_and_approval(self):
        row=self.prepare(self.attach());row=self.decide(row,'approve',plan_digest=row['plan_digest'])
        changed=descriptor(row['sha256']);changed['install_location']='/srv/different-location'
        with self.db() as db:c.save(db,row['id'],row['sha256'],c.interpret(row['sha256'],envelope(changed)))
        with self.db() as db:
            value=db.execute(select(s.reviews).where(s.reviews.c.id==row['id'])).mappings().one()
            self.assertEqual(value['status'],'pending_review');self.assertIsNone(value['approved_by']);self.assertIsNone(value['plan_digest'])

    def test_refresh_identical_context_preserves_plan_but_advances_revision(self):
        row=self.prepare(self.attach());row=self.decide(row,'approve',plan_digest=row['plan_digest'])
        with self.db() as db:c.save(db,row['id'],row['sha256'],c.interpret(row['sha256'],envelope(descriptor(row['sha256']))))
        with self.db() as db:
            current=db.execute(select(s.reviews).where(s.reviews.c.id==row['id'])).mappings().one()
            self.assertEqual(current['status'],'approved');self.assertEqual(current['plan_digest'],row['plan_digest'])

    def test_acknowledge_a_receipt_is_not_approval(self):
        text=json.dumps({'schema':'alfador.ffxiv.world-peer-installation.v1','role':'addon','installed':True})
        self.event['sha256']=hashlib.sha256(text.encode()).hexdigest();row=self.arrived()
        with self.db() as db:c.configure(db,True);c.save(db,row['id'],row['sha256'],c.interpret(row['sha256'],envelope(text=text)))
        with self.db() as db:row=s.public(db.execute(select(s.reviews).where(s.reviews.c.id==row['id'])).mappings().one())
        result=self.decide(row,'acknowledge',plan_digest=None)
        self.assertEqual(result['status'],'acknowledged');self.assertIsNone(result['approved_by']);self.assertIsNone(result['approval_expires_at'])

    def test_bounded_enrichment_skips_when_not_enabled(self):
        with patch('app.alfador_tracker.database.session',self.db),patch('questlog_handoff_reviews.transport.fetch_context') as fetch:
            self.assertFalse(c.enrich()['context_enabled']);fetch.assert_not_called()

    def test_enrichment_reads_once_until_explicit_refresh(self):
        row=self.arrived()
        with self.db() as db:c.configure(db,True)
        with patch('app.alfador_tracker.database.session',self.db),patch('questlog_handoff_reviews.transport.fetch_context',return_value=envelope(descriptor(row['sha256']))) as fetch:
            self.assertEqual(c.enrich()['documents_read'],1);self.assertEqual(c.enrich()['documents_read'],0)
            self.assertEqual(fetch.call_count,1)

    def test_document_summary_without_publisher_sidecar(self):
        text='# Journal diagnosis\n\nFrom: Add-on developer\nTo: Server A; Core\n\nThe journal reader omits completed quest references.\n\n## Fix\nUse the matched codec.\n'
        value=c.interpret(hashlib.sha256(text.encode()).hexdigest(),envelope(text=text))
        self.assertEqual(value['kind'],'documentation')
        self.assertIn('journal reader omits',value['document_summary'])
        self.assertEqual(value['declared_recipients'],['Server A','Core'])
        self.assertIn('Fix',value['document_sections']);self.assertFalse(value['approval_ready'])

    def test_publisher_schema_is_a_reference_not_an_installer(self):
        text=json.dumps({'$schema':'https://json-schema.org/draft/2020-12/schema',
            'type':'object','properties':{'schema':{'const':c.SCHEMA}}})
        value=c.interpret(hashlib.sha256(text.encode()).hexdigest(),envelope(text=text))
        self.assertEqual(value['kind'],'documentation')
        self.assertEqual(value['document_title'],'Handoff publisher description format')
        self.assertIn('not an installer',value['document_summary'])
        self.assertFalse(value['approval_ready'])
        self.assertFalse(any('Do not guess who should install' in error for error in value['errors']))

    def test_singular_source_review_recipient_with_inline_purpose(self):
        text='# WoW Forever activity advice routing\n\nRecipient: Core source maintainer. Purpose: review the source patch. No installation.\n'
        value=c.interpret(hashlib.sha256(text.encode()).hexdigest(),envelope(text=text))
        self.assertEqual(value['declared_recipients'],['Core source maintainer'])
        self.assertEqual(value['kind'],'documentation')
        self.assertFalse(value['approval_ready'])
        from . import bridge
        self.assertEqual(bridge.routes(value,'acknowledge'),['server_b'])


    def test_publication_bound_to_exact_artifact_supplies_routing(self):
        value=envelope();metadata={'schema':'alfador.shared-handoff.v1','sha256':'a'*64,
            'source_team':'server-b','recipients':['server-a'],'note':'Review the matched release.'}
        raw=json.dumps(metadata)
        value['publication']={'state':'available','text':raw,'sha256':hashlib.sha256(raw.encode()).hexdigest()}
        result=c.interpret('a'*64,value)
        self.assertEqual(result['declared_publisher'],'server-b');self.assertEqual(result['declared_recipients'],['server-a'])
        self.assertFalse(result['approval_ready'])
        result=c.interpret('b'*64,value);self.assertIsNone(result['declared_publisher'])

    def test_backfill_does_not_starve_later_arrivals(self):
        with self.db() as db:
            c.configure(db,True)
            for number in range(7):s.arrival(db,{**self.event,'path':'batch/item'+str(number)+'.zip'},1000+number)
        with patch('app.alfador_tracker.database.session',self.db),patch('questlog_handoff_reviews.transport.fetch_context',return_value=envelope()):
            self.assertEqual(c.enrich()['documents_read'],7)
            self.assertEqual(c.enrich()['documents_read'],0)

    def test_human_readable_browser_no_receipt_install_button(self):
        node=shutil.which('node')
        if not node:self.skipTest('Node required for DOM test')
        source=Path('app/questlog_web/static/questlog_web/handoff-reviews.20261114-context05.js').read_text()
        harness=r'''
const vm=require('vm'),assert=require('assert');
class E {constructor(){this.children=[];this.handlers={};this.dataset={};this.value='';this.textContent='';this.classList={contains:()=>false,add:()=>{},remove:()=>{}};}replaceChildren(){this.children=[];}appendChild(n){if(n.parent)n.remove();this.children.push(n);n.parent=this;}remove(){if(this.parent)this.parent.children=this.parent.children.filter(n=>n!==this);}querySelector(selector){const key=selector.includes('confirmation')?'handoffConfirmation':'handoffFeedback';return this.children.find(n=>Object.hasOwn(n.dataset,key))||null;}setAttribute(){}focus(){}scrollIntoView(){}addEventListener(k,fn){this.handlers[k]=fn;}get selectedOptions(){return [];}}
const elements={},calls=[],desc=DESC;
const receipt={id:'00000000-0000-0000-0000-000000000001',path:'receipt.json',status:'pending_review',revision:2,sha256:'c'.repeat(64),plan_digest:null,approval_context_ready:false,context:{kind:'receipt',description:null,document_title:'Desktop installation receipt',declared_publisher:'Desktop',declared_recipients:[],document_text:'<script>doNotExecute()</script>',reported_status:'Publisher reports installed',errors:[],missing_fields:[]}};
const action={...receipt,id:'00000000-0000-0000-0000-000000000002',path:'release.zip',status:'ready',sha256:'a'.repeat(64),plan_digest:'b'.repeat(64),approval_context_ready:true,plan:{summary:'Reviewed',command:desc.proposed_command},context:{kind:'action_request',description:desc,document_text:null,document_state:'not_text',approval_ready:true,errors:[],missing_fields:[]}};
const box={console,Map,Date,URLSearchParams,AbortController,window:{location:{search:''}},confirm:()=>{throw Error('Native confirmation must not be used');},document:{readyState:'complete',hidden:false,getElementById:id=>elements[id]||(elements[id]=new E()),createElement:()=>new E(),addEventListener:()=>{}},MutationObserver:class{observe(){}},setTimeout:()=>1,clearTimeout:()=>{},csrfFetch:async(url,opt)=>{calls.push({url,opt});let value;if(opt.method==='POST')value={review:action};else if(url.includes('/handoff-reviews/'))value={reviews:[receipt,action],pending_count:2,context_enabled:true,monitor_enabled:true};else value={configs:[],guilds:[]};return {ok:true,json:async()=>value};}};
const flatten=n=>[n,...n.children.flatMap(flatten)];vm.createContext(box);vm.runInContext(CODE,box);
(async()=>{await new Promise(r=>setImmediate(r));const groups=elements['handoff-rows'].children;
const receiptNodes=flatten(groups[0]);assert(receiptNodes.some(n=>n.textContent==='Acknowledge — no installation'));assert(!receiptNodes.some(n=>n.textContent==='Approve exact action'));assert(receiptNodes.some(n=>n.textContent==='<script>doNotExecute()</script>'));
const actionNodes=flatten(groups[1]);assert(actionNodes.some(n=>n.textContent==='/srv/alfador-core'));const approve=actionNodes.find(n=>n.textContent==='Approve exact action');await approve.handlers.click();const confirm=flatten(groups[1]).find(n=>n.textContent==='Confirm approval');await confirm.handlers.click();const post=calls.find(c=>c.opt.method==='POST');assert.equal(JSON.parse(post.opt.body).expected_revision,2);assert(!calls.some(c=>c.url.includes('execute')));})().catch(e=>{console.error(e);process.exitCode=1});
'''.replace('DESC',json.dumps(descriptor('a'*64))).replace('CODE',json.dumps(source))
        result=subprocess.run([node,'-e',harness],capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)
