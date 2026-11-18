/* Actual versioned UI, synthetic transport only. No production credentials. */
const {chromium} = require(process.env.PLAYWRIGHT_MODULE);
const assert = require('node:assert/strict');
const fs = require('node:fs');
(async () => {
  const fixture = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
  const browser = await chromium.launch({headless:true, ...(process.env.PLAYWRIGHT_CHROMIUM ? {executablePath:process.env.PLAYWRIGHT_CHROMIUM}: {})});
  try {
    const page = await browser.newPage({viewport:{width:1100,height:650}});
    const errors=[], posts=[], dispatcherPosts=[], workflowPosts=[], reviewQueries=[]; let deny=false;
    const worker={id:'00000000-0000-0000-0000-000000000010',team:'addon',worktree:'G:\\Projects\\Synthetic-Worker',
      chat_id:'synthetic-worker-chat',enabled:true,verification_sha256:'c'.repeat(64),last_seen_at:0,revision:1};
    let dispatcherTasks=[{id:'00000000-0000-0000-0000-000000000011',revision:1,state:'pending_approval',display_state:'pending_approval',
      action:'install',team:'addon',instructions:'Synthetic install only',worktree:worker.worktree,artifact_sha256:'d'.repeat(64),
      checks:['synthetic-check'],deployment:{package_version:'synthetic-v1',prerequisites:['Synthetic baseline'],install_steps:'Pinned synthetic procedure',
        verify_steps:'Synthetic checks',rollback_steps:'Synthetic rollback',restart_impact:'None'},recipe_id:'synthetic-recipe',recipe_sha256:'e'.repeat(64)}];
    page.on('pageerror',error=>errors.push(error.message));
    page.on('dialog',()=>{throw Error('Native dialog should not be required');});
    const description={title:'Core test handoff',summary:'A'.repeat(1100),publisher:'Core',recipients:['Server A'],
      handoff_id:'synthetic',kind:'action_request',requested_action:'review_only',target:'server_a',
      install_location:'/srv/ch-webserver',changes:['Reviewed change'],prerequisites:['Reviewed baseline'],
      restart_impact:'None in test',rollback:'No runtime changed',proposed_command:'Review this exact synthetic handoff.',related:[]};
    let row={id:'00000000-0000-0000-0000-000000000001',path:'test.zip',revision:2,sha256:'a'.repeat(64),status:'pending_review',
      plan:null,plan_digest:null,approval_context_ready:true,
      context:{description,kind:'action_request',approval_ready:true,document_state:'not_text',errors:[],missing_fields:[]},
      followup:{delivery:[{state:'shared_exchange_published'}],routing_missing:false,progress:{label:'Teams confirmed receipt. Completion evidence is still pending.'},team_reports:[{recipient:'server_b',status:'received',summary:'Receiver captured this owner decision.'}]}};
    await page.route('**/*',async route=>{
      const request=route.request(),url=new URL(request.url());
      if(url.pathname==='/admin/')return route.fulfill({contentType:'text/html',body:fixture.html});
      if(url.pathname.endsWith('handoff-reviews.20261116-simple03.js'))return route.fulfill({contentType:'application/javascript',body:fixture.js});
      if(url.pathname.endsWith('questlog-dispatcher.20261116-receipt03.js'))return route.fulfill({contentType:'application/javascript',body:fixture.dispatcher});
      if(url.pathname.endsWith('.css'))return route.fulfill({contentType:'text/css',body:''});
      if(url.pathname==='/api/admin/questlog-dispatcher/workflow/'){
        const body=request.postDataJSON();workflowPosts.push(body);
        if(body.operation==='bind_review'){
          assert.equal(body.review_id,row.id);assert.equal(body.expected_review_revision,row.revision);
          assert.equal(body.candidate.action,'review');assert.equal(body.candidate.instructions,row.plan.command);
          const task={...dispatcherTasks[0],id:'00000000-0000-0000-0000-000000000031',revision:1,
            state:'pending_approval',display_state:'pending_approval',action:'review',
            workflow:{state:'awaiting_decision',review_id:row.id}};
          dispatcherTasks.push(task);return route.fulfill({json:{task}});
        }
        const index=dispatcherTasks.findIndex(task=>task.id===body.task_id);assert(index>=0);
        if(body.operation==='reject'){
          assert.equal(body.reason,'Add the required rollback verification.');
          dispatcherTasks[index]={...dispatcherTasks[index],revision:2,state:'cancelled',display_state:'cancelled',
            workflow:{...dispatcherTasks[index].workflow,state:'rejected',reason:body.reason}};
        } else if(body.operation==='approve'){
          assert.equal(body.expected_revision,1);
          dispatcherTasks[index]={...dispatcherTasks[index],revision:2,state:'queued',display_state:'queued',
            workflow:{...dispatcherTasks[index].workflow,state:'approved'}};
        } else throw Error('Unexpected workflow operation');
        return route.fulfill({json:{task:dispatcherTasks[index]}});
      }
      if(url.pathname==='/api/admin/questlog-dispatcher/'){
        if(request.method()==='POST'){
          const body=request.postDataJSON();dispatcherPosts.push(body);
          if(body.operation==='approve'){
            assert.equal(body.task_id,dispatcherTasks[0].id);assert.equal(body.expected_revision,1);
            dispatcherTasks[0]={...dispatcherTasks[0],revision:2,state:'queued',display_state:'queued'};
          }
          if(body.operation==='resume_operator'){
            assert.equal(body.expected_revision,dispatcherTasks[0].revision);
            assert.equal(body.expected_wait_revision,dispatcherTasks[0].operator_wait.revision);
            dispatcherTasks[0]={...dispatcherTasks[0],revision:dispatcherTasks[0].revision+1,state:'running',
              display_state:'waiting_for_operator_terminal',operator_wait:{...dispatcherTasks[0].operator_wait,state:'released'}};
          }
          if(body.operation==='assign'){
            assert.equal(body.task.action,'implement');assert.equal(body.task.deployment,null);assert.equal(body.task.recipe_id,null);
          }
          return route.fulfill({json:{task:dispatcherTasks[0]}});
        }
        return route.fulfill({json:{policy:{enabled:true},workers:[worker],tasks:dispatcherTasks}});
      }
      if(url.pathname.endsWith('/history/'))return route.fulfill({json:{events:[{created_at:1000,action:'arrival',revision:1}]}});
      if(request.method()==='POST'){
        const body=request.postDataJSON();posts.push(body);
        if(deny)return route.fulfill({status:409,json:{error:'review_changed_reload_required'}});
        assert.equal(body.expected_revision,row.revision);assert.equal(body.sha256,row.sha256);
        if(body.action==='prepare')row={...row,revision:row.revision+1,status:'ready',plan:body.plan,plan_digest:'b'.repeat(64)};
        else if(body.action==='approve' || body.action==='approve_sender'){
          if(body.action==='approve_sender')assert.equal(body.context_digest,row.context.context_digest);
          row={...row,revision:row.revision+1,status:'approved',plan:row.plan||{summary:row.context.description.summary,
            action:row.context.description.requested_action,target:row.context.description.target,command:row.context.description.proposed_command}};
          dispatcherTasks=dispatcherTasks.map(task=>task.workflow?.review_id===row.id ?
            {...task,state:'queued',display_state:'queued',workflow:{...task.workflow,state:'approved'}} : task);
        }
        return route.fulfill({json:{review:row}});
      }
      if(url.pathname==='/api/admin/handoff-reviews/'){
        if(row.context && !row.context.context_digest)row.context.context_digest='f'.repeat(64);
        const view=url.searchParams.get('view');reviewQueries.push(view);
        const rejected={...row,id:'00000000-0000-0000-0000-000000000002',status:'rejected',context:{...row.context,description:{...description,title:'Rejected test handoff'}}};
        const rows=view==='rejected'?[rejected]:view==='approved'?(row.status==='approved'?[row]:[]):row.status==='approved'?[]:[row];
        return route.fulfill({json:{reviews:rows,view,counts:{pending:row.status==='approved'?0:1,approved:row.status==='approved'?1:0,rejected:1},
          pending_count:row.status==='approved'?0:1,context_enabled:true,monitor_enabled:true,last_poll_at:1000,has_more:false}});
      }
      return route.fulfill({json:{configs:[],guilds:[],channels:[]}});
    });
    await page.goto('http://questlog-fixture.invalid/admin/?tab=handoff-reviews&handoff=00000000-0000-0000-0000-000000000001');
    assert.equal(await page.locator('#dispatcher-register').isVisible(),false);
    assert.equal(await page.locator('#dispatcher-assign').isVisible(),false);
    await page.getByRole('tab',{name:'Rejected (1)',exact:true}).click();
    await page.getByRole('heading',{name:'Rejected test handoff',exact:true}).waitFor();
    assert.equal(new URL(page.url()).searchParams.has('handoff'),false);
    assert.equal(posts.length,0);
    await page.getByRole('tab',{name:'Pending (1)',exact:true}).click();
    const card=page.locator('[data-review-id]');
    await card.getByText('Published to shared exchange; team receipt is separate',{exact:true}).waitFor();
    await card.getByText('received: Receiver captured this owner decision.',{exact:true}).waitFor();
    await card.getByText('Teams confirmed receipt. Completion evidence is still pending.',{exact:true}).waitFor();
    assert.equal(await page.locator('#handoff-plan-form,#handoff-dispatch-worker,#handoff-dispatch-checks').count(),0);
    assert.equal(await card.locator('select,textarea').count(),0);
    await card.getByText('A'.repeat(1100),{exact:true}).waitFor();
    await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));
    await page.waitForTimeout(150);
    await card.getByRole('button',{name:'Approve review only',exact:true}).waitFor();
    await card.getByRole('button',{name:'History',exact:true}).click();
    await card.locator('details[open]').filter({hasText:'arrival'}).waitFor();
    await card.getByRole('button',{name:'Approve review only',exact:true}).click();
    await card.getByRole('button',{name:'Confirm approval',exact:true}).click();
    await page.getByText('Review decision saved. No installation or automatic work was started.',{exact:true}).waitFor();
    await page.getByText('No pending handoffs.',{exact:true}).waitFor();
    assert.deepEqual(posts.map(p=>p.action),['approve_sender']);
    await page.getByRole('tab',{name:'Approved (1)',exact:true}).click();
    await card.getByRole('button',{name:'Revoke approval',exact:true}).waitFor();
    assert(new URL(page.url()).searchParams.get('handoff_status')==='approved');
    await page.setViewportSize({width:3000,height:900});
    assert.equal(await card.locator('.handoff-grid').evaluate(e=>getComputedStyle(e).gridTemplateColumns.split(' ').length),3);
    await page.setViewportSize({width:375,height:800});
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth),true);
    await page.setViewportSize({width:1100,height:650});
    deny=true;
    await card.getByRole('button',{name:'Revoke approval',exact:true}).click();
    await card.getByRole('button',{name:'Confirm revoke',exact:true}).click();
    await card.locator('[data-handoff-feedback]').filter({hasText:'review_changed_reload_required'}).waitFor();
    assert.equal(posts.filter(p=>p.action==='revoke').length,1);
    assert.equal(await page.locator('#dispatcher-console').evaluate(e=>e.open),true);
    await page.getByRole('button',{name:'Approve install',exact:true}).click();
    assert.equal(dispatcherPosts.length,0);
    await page.locator('[data-dispatcher-confirm]').getByRole('button',{name:'Confirm action',exact:true}).click();
    await page.getByRole('button',{name:'Approve install',exact:true}).waitFor({state:'detached'});
    await page.getByText('Advanced: manually assign development work',{exact:true}).click();
    await page.locator('#dispatcher-target').selectOption(worker.id);
    await page.locator('#dispatcher-action').selectOption('implement');
    await page.locator('#dispatcher-artifact').fill('a'.repeat(64));
    await page.locator('#dispatcher-instructions').fill('Implement the exact synthetic task.');
    await page.locator('#dispatcher-checks').fill('synthetic-check');
    await page.getByRole('button',{name:'Assign to automatic development queue',exact:true}).click();
    await page.waitForFunction(()=>document.getElementById('dispatcher-instructions').value==='');
    assert.deepEqual(dispatcherPosts.map(p=>p.operation),['approve','assign']);
    assert(reviewQueries.includes('pending')&&reviewQueries.includes('approved')&&reviewQueries.includes('rejected'));
    row={...row,status:'pending_review',approval_context_ready:false,plan:null,
      context:{kind:'documentation',document_title:'Source-only queue candidate',document_summary:'Review source; not an installer.',
        document_state:'not_text',approval_ready:false,errors:[],missing_fields:[]},
      supporting_metadata:[{id:'00000000-0000-0000-0000-000000000099',path:'queue.zip.intent.json',sha256:'f'.repeat(64),status:'pending_review'}]};
    await page.getByRole('tab',{name:'Pending (0)',exact:true}).click();
    await card.getByRole('heading',{name:'Source-only queue candidate',exact:true}).waitFor();
    assert.deepEqual(errors,[]);
    assert.equal(await card.getByRole('button',{name:'Acknowledge — no installation',exact:true}).count(),1,await card.innerText());
    await card.getByRole('button',{name:'Acknowledge — no installation',exact:true}).waitFor();
    assert.equal(await card.getByRole('button',{name:'Review proposed action',exact:true}).count(),0);
    assert.equal(await card.getByRole('button',{name:'Request missing details',exact:true}).count(),0);
    await card.getByText('Source archive — not an installer. Sender instructions are shown above; archive contents were not executed.',{exact:true}).waitFor();
    await card.getByText('Supporting metadata — no separate approval',{exact:true}).click();
    await card.getByRole('button',{name:'Metadata history',exact:true}).click();
    await card.getByText('Metadata history: queue.zip.intent.json',{exact:true}).waitFor();
    assert.equal(await page.locator('[data-review-id]').count(),1);
    const old={...dispatcherTasks[0],id:'00000000-0000-0000-0000-000000000021',state:'pending_approval',display_state:'pending_approval',revision:1,
      workflow:{state:'awaiting_decision',reason:'',review_id:null}};
    dispatcherTasks=[old];await page.evaluate(()=>document.dispatchEvent(new Event('questlog-workflow-changed')));
    await page.getByRole('button',{name:'Reject and request revision',exact:true}).click();
    await page.getByRole('button',{name:'Send rejection feedback',exact:true}).click();assert.equal(workflowPosts.length,0);
    await page.locator('#dispatcher-tasks textarea').fill('Add the required rollback verification.');
    await page.getByRole('button',{name:'Send rejection feedback',exact:true}).click();
    await page.getByText('Add the required rollback verification.',{exact:true}).waitFor();
    dispatcherTasks.push({...old,id:'00000000-0000-0000-0000-000000000022',artifact_sha256:'b'.repeat(64),
      workflow:{state:'awaiting_decision',reason:'',replaces_task_id:old.id,review_id:null}});
    await page.evaluate(()=>document.dispatchEvent(new Event('questlog-workflow-changed')));
    await page.getByRole('button',{name:'Approve install',exact:true}).click();assert.equal(workflowPosts.length,1);
    await page.locator('[data-dispatcher-confirm]').getByRole('button',{name:'Confirm action',exact:true}).click();
    await page.getByRole('button',{name:'Approve install',exact:true}).waitFor({state:'detached'});
    assert.deepEqual(workflowPosts.map(value=>value.operation),['reject','approve']);
    assert.notEqual(workflowPosts[0].task_id,workflowPosts[1].task_id);
    const linkedId='00000000-0000-0000-0000-000000000031';
    dispatcherTasks.push({...old,id:linkedId,state:'pending_approval',display_state:'pending_approval',action:'review',
      workflow:{state:'awaiting_decision',review_id:row.id}});
    deny=false;row={...row,revision:1,status:'ready',plan:{summary:'Ready sender plan',action:'review_only',target:'addon',command:description.proposed_command},plan_digest:'b'.repeat(64),approval_context_ready:true,
      execution:{requires_execution:false,approval_available:true,task_id:linkedId,state:'pending_approval'},
      context:{description:{...description,title:'Linked exact review',target:'addon'},kind:'action_request',approval_ready:true,
        document_state:'not_text',errors:[],missing_fields:[]},supporting_metadata:[]};
    await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));
    await card.getByRole('heading',{name:'Linked exact review',exact:true}).waitFor();
    await card.getByRole('button',{name:'Approve action',exact:true}).waitFor();
    assert.equal(workflowPosts.some(p=>p.operation==='bind_review'),false);
    assert.equal(dispatcherTasks.at(-1).state,'pending_approval');
    await card.getByRole('button',{name:'Approve action',exact:true}).click();
    await card.getByRole('button',{name:'Confirm approval',exact:true}).click();
    await page.waitForFunction(()=>document.querySelector('#handoff-status')!==null);
    await page.waitForTimeout(100);
    assert.equal(dispatcherTasks.at(-1).state,'queued');
    dispatcherTasks=[{...dispatcherTasks.at(-1),state:'completed',display_state:'completed',delivered_artifacts:[{name:'executor-result-fixture.json',sha256:'d'.repeat(64)}],
      procedure:{execution_id:'native-fixture-execution',verified_steps:[0,1],step_count:2,state:'completed',
        receipts:[{index:0,phase:'verified',sha256:'c'.repeat(64)}]}}];
    await page.evaluate(()=>document.dispatchEvent(new Event('questlog-workflow-changed')));
    await page.getByText('native-fixture-execution',{exact:true}).waitFor();
    await page.getByText('2 / 2',{exact:true}).waitFor();
    await page.getByText('Receipts received by QuestLog:',{exact:true}).waitFor();
    await page.getByText('Native step receipts',{exact:true}).click();
    await page.locator('#dispatcher-tasks pre').filter({hasText:'"phase": "verified"'}).waitFor();
    dispatcherTasks=[{...dispatcherTasks[0],state:'blocked',display_state:'waiting_for_operator',revision:12,
      operator_wait:{state:'waiting',revision:4,step_sha256:'b'.repeat(64),instructions:'Run the exact local terminal command.'}}];
    await page.evaluate(()=>document.dispatchEvent(new Event('questlog-workflow-changed')));
    await page.getByText('No timeout. No password is stored or sent to QuestLog.',{exact:true}).waitFor();
    await page.getByRole('button',{name:'I am ready — authorize this unchanged step',exact:true}).click();
    await page.getByRole('button',{name:'Confirm action',exact:true}).click();
    await page.getByText('waiting for operator terminal',{exact:true}).waitFor();
    assert.equal(dispatcherPosts.at(-1).operation,'resume_operator');
    row={...row,status:'approved',plan:{...row.plan,action:'install'},execution:{requires_execution:true,
      approval_available:false,task_id:null,state:'approved_not_queued',
      label:'Your approval is saved, but no execution task was linked. Automatic execution and completion are not recorded.'}};
    await page.getByRole('tab',{name:'Approved (1)',exact:true}).click();
    await card.getByText(row.execution.label,{exact:true}).waitFor();
    assert.equal(await card.getByRole('button',{name:'Review proposed action',exact:true}).count(),0);
    assert.equal(await card.getByRole('button',{name:'Approve exact action',exact:true}).count(),0);
    await card.getByText(/You already approved this\. That decision is preserved/).waitFor();
    assert.deepEqual(errors,[]);
    console.log(JSON.stringify({status:'passed',real_chromium:true,inline_review:true,long_summary:true,
      read_only_plan_survives_poll:true,no_approver_routing_form:true,single_atomic_sender_decision:true,history_opens:true,explicit_approval:true,inline_conflict:true,no_blind_retry:true,
      automatic_development_assignment:true,separate_install_approval:true,dispatcher_inline_confirmation:true,
      status_tabs:true,advanced_forms_hidden:true,responsive_cards:true,rejection_reason_required:true,
      replacement_requires_fresh_approval:true,linked_review_approval_queues_task:true,native_procedure_receipts_visible:true,
      historical_unqueued_approval_visible:true,no_unlinked_install_approval_button:true,operator_wait_resume_visible:true,production_writes:false}));
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
