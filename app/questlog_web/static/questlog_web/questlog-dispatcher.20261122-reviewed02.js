/* Central owner task queue; no received packet is evaluated as JavaScript. */
(() => {
  'use strict';
  const start = () => {
    const root=document.getElementById('dispatcher-console'),panel=document.getElementById('panel-work-approvals');if(!root||!panel)return;
    const el=id=>document.getElementById(id),url='/api/admin/questlog-dispatcher/';
    let busy=false,timer=null,confirming=false,selectionShown=false;
    const params=new URLSearchParams(location.search),selectedTask=params.get('dispatcher_task');
    const labels={pending:'Pending',approved:'Approved',active:'Active',completed:'Completed',rejected:'Rejected / revoked / cancelled',attention:'Needs attention',reviewed:'Reviewed failures',all:'All'};
    let view=params.get('work_status'),viewInitialized=Object.hasOwn(labels,view),latestData=null;
    if(!viewInitialized)view='pending';
    const revoked=task=>task.authorized_until===0&&task.workflow?.state!=='rejected'&&!['completed','failed'].includes(task.state);
    const category=task=>task.state==='failed'&&task.failure_acknowledged?'reviewed':
      revoked(task)||task.workflow?.state==='rejected'||task.state==='cancelled'?'rejected':
      task.state==='pending_approval'?'pending':task.state==='completed'?'completed':
      ['blocked','failed','reconcile_required'].includes(task.state)||task.blocking_dependencies?.length||
      ['waiting_for_device','waiting_for_runner_verification'].includes(task.display_state)?'attention':'active';
    const approved=task=>!revoked(task)&&task.state!=='cancelled'&&(task.workflow?.state==='approved'||(!task.workflow&&Number.isInteger(task.approval_revision)));
    const visible=()=>!document.hidden&&!panel.classList.contains('hidden');
    const node=(tag,text)=>{const n=document.createElement(tag);n.textContent=text;return n;};
    const status=text=>{el('dispatcher-status').textContent=text;};
    const request=async(body,workflow=false)=>{
      const controller=new AbortController(),timeout=setTimeout(()=>controller.abort(),15000);
      try {const response=await csrfFetch(workflow?url+'workflow/':url,{method:body?'POST':'GET',cache:'no-store',signal:controller.signal,
        headers:{Accept:'application/json',...(body?{'Content-Type':'application/json'}:{})},...(body?{body:JSON.stringify(body)}:{})});
        const value=await response.json();if(!response.ok)throw Error(value.error||'Dispatcher request failed');return value;
      } finally {clearTimeout(timeout);}
    };
    const button=(text,fn)=>{const n=node('button',text);n.type='button';n.addEventListener('click',fn);return n;};
    const confirmAction=(card,label,body,output)=>{
      card.querySelector('[data-dispatcher-confirm]')?.remove();confirming=true;
      const box=node('div',label);box.dataset.dispatcherConfirm='true';
      box.appendChild(button('Confirm action',async()=>{confirming=false;box.remove();await mutate(body,output,Boolean(body.workflow));}));
      box.appendChild(button('Cancel confirmation',()=>{confirming=false;box.remove();}));card.appendChild(box);
    };
    const field=(box,label,value)=>{const p=node('p','');p.appendChild(node('strong',label+': '));p.appendChild(node('span',String(value)));box.appendChild(p);};
    async function mutate(body,output,workflow=false){
      const value={...body};delete value.workflow;
      try {output.textContent='Saving…';await request(value,workflow);await load();}
      catch(error){output.textContent=error.message+' — no automatic retry was made.';}
    }
    function render(data){
      latestData=data;
      el('dispatcher-workers').replaceChildren();el('dispatcher-tasks').replaceChildren();
      if(!data.policy){status('Dispatcher setup has not been initialized. Existing handoff reviews still work.');return;}
      const counts=Object.fromEntries(Object.keys(labels).map(key=>[key,0]));counts.all=data.tasks.length;
      for(const task of data.tasks){counts[category(task)]++;if(approved(task))counts.approved++;}
      if(!viewInitialized){
        const selected=data.tasks.find(task=>task.id===selectedTask);
        view=selected?category(selected):counts.pending?'pending':counts.attention?'attention':counts.active?'active':counts.completed?'completed':'all';
        viewInitialized=true;
      }
      for(const [name,label] of Object.entries(labels)){
        const tab=el('work-tab-'+name);tab.textContent=label+' ('+counts[name]+')';
        tab.setAttribute('aria-selected',String(name===view));tab.tabIndex=name===view?0:-1;
      }
      el('dispatcher-tasks').setAttribute('aria-labelledby','work-tab-'+view);
      el('dispatcher-view-help').textContent=view==='pending'?'Exact work requests awaiting an owner decision. Handoffs awaiting sender details remain in Handoff reviews.':
        view==='approved'?'Owner approval is recorded for these tasks. Check each current work state and result; approval alone is not completion or renewed execution permission.':
        view==='attention'?'Unreviewed failures, stalled dispatches and blocked work.':
        view==='reviewed'?'Failures you have reviewed. Open a task to see its original result.':
        view==='active'?'Queued and in-progress work. Being active is not a completion receipt.':
        view==='completed'?'Completed task history; inspect each result and received receipt hashes.':
        view==='rejected'?'Rejected, revoked or cancelled work. Nothing in this view is queued for execution.':'All task requests and history.';
      status(`Central dispatcher ${data.policy.enabled?'enabled':'disabled'}; development assignments queue automatically; deployments require separate approval. Receipt transport is not verified chat execution.`);
      const names={'520cc8a3-2977-42c7-a9fe-0b65c044bc9d':'WoW','eae780be-d69d-49b8-91da-9d23d1a33e28':'FFXIV','dc35a511-4fd2-44a8-bc44-982e1ac947ff':'Desktop','da6d9b9b-cf6d-4da4-82f3-fb5b63e19472':'Server B Core','c4235d1b-562b-4b1f-b2dc-440ad64d1860':'Server A'};
      const select=el('dispatcher-target'),current=select.value;
      select.replaceChildren(node('option','Select registered worker'));
      select.options[0].value='';
      for(const worker of data.workers){
        const option=node('option',(names[worker.id]||worker.team)+' — '+worker.worktree);option.value=worker.id;select.appendChild(option);
        const card=node('article','');card.className='handoff-card';card.appendChild(node('h4',names[worker.id]||worker.team));
        field(card,'Workspace',worker.worktree);field(card,'Registered chat',worker.chat_id);
        field(card,'Worker',worker.enabled?'Enabled':'Disabled');field(card,'Chat verification',worker.verification_sha256?'Operator-reviewed evidence recorded':'Unverified — read-only review tasks only');
        field(card,'Registered actions',(worker.allowed_actions||[]).join(', ')||'Not supplied');
        field(card,'Last contact',worker.last_seen_at?new Date(worker.last_seen_at*1000).toLocaleString():'Not contacted');
        const output=node('p','');output.setAttribute('role','status');card.appendChild(output);
        card.appendChild(button(worker.enabled?'Disable worker':'Enable registered worker',()=>{
          confirmAction(card,'Change only this worker enabled state? No installation permission is added.',
            {operation:'set_worker_enabled',worker_id:worker.id,expected_revision:worker.revision,enabled:!worker.enabled},output);
        }));el('dispatcher-workers').appendChild(card);
      }
      select.value=current;
      const priority=task=>task.state==='pending_approval'?0:['reconcile_required','blocked'].includes(task.state)?1:['completed','failed','cancelled'].includes(task.state)?3:2;
      const tasks=data.tasks.filter(task=>view==='all'||(view==='approved'?approved(task):category(task)===view)).sort((a,b)=>priority(a)-priority(b)||b.queue_order-a.queue_order);
      for(const task of tasks){
        const card=node('article','');card.className='handoff-card';card.id='dispatcher-task-'+task.id;
        card.appendChild(node('h4',task.action+' — '+(names[task.worker_id]||task.team)));
        field(card,'Task / request ID',task.id);
        field(card,'State',revoked(task)&&task.state==='reconcile_required'?'Revoked — reconciliation pending':task.display_state.replaceAll('_',' '));field(card,'Instructions',task.instructions);
        field(card,'Target',task.worktree);field(card,'Artifact SHA-256',task.artifact_sha256);
        field(card,'Required checks',task.checks.join(', '));
        if(task.blocking_dependencies?.length)field(card,'Cannot run: failed or cancelled dependency',task.blocking_dependencies.join(', '));
        if(task.failure_acknowledged)field(card,'Failure review','Acknowledged');
        if(task.last_report)field(card,'Latest report',task.last_report);
        for(const artifact of task.delivered_artifacts||[]){
          if(!artifact.findings)continue;
          field(card,artifact.findings.truncated?'Worker findings — excerpt':'Worker findings',artifact.findings.text);
          if(artifact.findings.truncated)field(card,'Findings coverage',
            `Showing ${[...artifact.findings.text].length} of ${artifact.findings.original_characters} characters; original text retained in the worker turn.`);
        }
        if(task.delivered_artifacts?.length){
          field(card,'Receipts received by QuestLog',String(task.delivered_artifacts.length));
          const received=node('details','');received.appendChild(node('summary','Received receipt hashes'));
          received.appendChild(node('pre',JSON.stringify(task.delivered_artifacts.map(({name,sha256})=>({name,sha256})),null,2)));card.appendChild(received);
        }
        if(task.workflow){
          if(task.workflow.proposer_worker_id)field(card,'Prepared by worker',task.workflow.proposer_worker_id);
          field(card,'Request decision',revoked(task)?'revoked':task.workflow.state.replaceAll('_',' '));
          if(revoked(task))field(card,'Original decision',task.workflow.state.replaceAll('_',' '));
          if(task.workflow.reason)field(card,'Your revision feedback',task.workflow.reason);
          if(task.workflow.state==='rejected')field(card,'Feedback delivery',task.workflow.feedback_received?'Worker acknowledged receipt — not completion':'Awaiting worker receipt');
          if(task.workflow.revision_task_id)field(card,'Read-only revision planning task',task.workflow.revision_task_id);
          if(task.workflow.replacement_task_id)field(card,'Revised request',task.workflow.replacement_task_id);
          if(task.workflow.replaces_task_id)field(card,'Replaces rejected request',task.workflow.replaces_task_id);
          if(task.workflow.review_id)field(card,'Linked handoff review',task.workflow.review_id);
        }
        if(revoked(task))field(card,'Execution authorization',task.state==='reconcile_required'?'Revoked. No new execution or retry is authorized. The original dispatch remains unresolved; no further cancellation is needed.':'Revoked. No new execution or retry is authorized.');
        if(task.procedure){
          field(card,'Native procedure execution',task.procedure.execution_id);
          field(card,'Verified procedure steps',task.procedure.verified_steps.length+' / '+task.procedure.step_count);
          field(card,'Current procedure state',task.procedure.state);
          const details=node('details','');details.appendChild(node('summary','Native step receipts'));
          details.appendChild(node('pre',JSON.stringify(task.procedure.receipts,null,2)));card.appendChild(details);
        }
        if(task.parent_task_id)field(card,'Parent work request',task.parent_task_id);
        if(task.follow_on_id)field(card,'Separate next-action request',task.follow_on_id);
        if(task.evidence){const details=node('details','');details.appendChild(node('summary','Completion evidence'));
          details.appendChild(node('pre',JSON.stringify(task.evidence,null,2)));card.appendChild(details);}
        if(task.deployment){
          for(const [key,value]of Object.entries(task.deployment))field(card,key.replaceAll('_',' '),Array.isArray(value)?value.join('; '):value);
          field(card,'Registered procedure',task.recipe_id+' / '+task.recipe_sha256);
        }
        const output=node('p','');output.setAttribute('role','status');card.appendChild(output);
        if(task.operator_wait && !revoked(task) && !['completed','failed','cancelled'].includes(task.state)){
          const wait=task.operator_wait;
          field(card,'Operator step',wait.instructions);
          field(card,'Human wait','No timeout. No password is stored or sent to QuestLog.');
          field(card,'Pinned step SHA-256',wait.step_sha256);
          if(['waiting','released'].includes(wait.state))card.appendChild(button('I am ready — authorize this unchanged step',()=>{
            confirmAction(card,'Renew authority for only this unchanged step, then run its pinned operator-step command in the target machine terminal. This does not grant passwordless sudo.',
              {operation:'resume_operator',task_id:task.id,expected_revision:task.revision,expected_wait_revision:wait.revision},output);
          }));
          if(wait.state==='executing')field(card,'Operator execution','Executing or awaiting exit reconciliation. Do not launch another copy.');
        }
        if(task.state==='pending_approval' && !task.workflow?.review_id)card.appendChild(button('Approve '+task.action,()=>{
          confirmAction(card,`Approve only ${task.action} for ${task.worktree}? Artifact ${task.artifact_sha256}. Review prerequisites, verification and rollback shown above.`,
            {operation:'approve',task_id:task.id,expected_revision:task.revision,workflow:Boolean(task.workflow)},output);
        }));
        if(task.state==='pending_approval' && task.workflow?.review_id){
          const link=node('a','Review and approve the linked handoff');link.href='/admin/?tab=handoff-reviews&handoff='+encodeURIComponent(task.workflow.review_id);card.appendChild(link);
        }
        if(task.state==='pending_approval' && !task.workflow?.review_id)card.appendChild(button('Reject and request revision',()=>{
          confirming=true;const box=node('div','Explain what needs changing. The rejected action will not run.');
          const reason=document.createElement('textarea');reason.maxLength=1200;reason.required=true;box.appendChild(reason);
          box.appendChild(button('Send rejection feedback',async()=>{
            if(!reason.value.trim()){reason.focus();return;}
            confirming=false;box.remove();await mutate({operation:'reject',task_id:task.id,expected_revision:task.revision,reason:reason.value.trim()},output,true);
          }));box.appendChild(button('Cancel',()=>{confirming=false;box.remove();}));card.appendChild(box);
        }));
        if(task.state==='failed'&&!task.failure_acknowledged)card.appendChild(button('Acknowledge failure',()=>{
          mutate({operation:'acknowledge_failure',task_id:task.id,expected_revision:task.revision},output);
        }));
        if(!revoked(task)&&!['completed','failed','cancelled'].includes(task.state))card.appendChild(button('Cancel / revoke task',()=>{
          confirmAction(card,'Revoke this exact task? An uncertain active turn retains its lock until reconciled.',
            {operation:'cancel',task_id:task.id,expected_revision:task.revision},output);
        }));
        el('dispatcher-tasks').appendChild(card);
      }
      if(!tasks.length)el('dispatcher-tasks').appendChild(node('p','No '+labels[view].toLowerCase()+' work requests.'));
      if(selectedTask && !selectionShown){
        const selected=document.getElementById('dispatcher-task-'+selectedTask);
        if(selected){selected.scrollIntoView({block:'center'});selectionShown=true;}
      }
    }
    async function load(){
      if(busy||confirming||!visible())return;busy=true;
      try{render(await request());}catch(error){status(error.message);}finally{busy=false;clearTimeout(timer);if(visible())timer=setTimeout(load,15000);}
    }
    el('dispatcher-register').addEventListener('submit',async event=>{
      event.preventDefault();
      try{const value=JSON.parse(el('dispatcher-registration').value);await request({operation:'register',registration:value,expected_revision:Number(el('dispatcher-worker-revision').value)});
        el('dispatcher-registration').value='';await load();}catch(error){status(error.message);}
    });
    el('dispatcher-assign').addEventListener('submit',async event=>{
      event.preventDefault();
      const task={worker_id:el('dispatcher-target').value,action:el('dispatcher-action').value,
        artifact_sha256:el('dispatcher-artifact').value.trim(),instructions:el('dispatcher-instructions').value,
        checks:el('dispatcher-checks').value.split('\n').map(v=>v.trim()).filter(Boolean),dependencies:[],timeout_seconds:1800,
        recipe_id:null,recipe_sha256:null,deployment:null};
      try{await request({operation:'assign',task});el('dispatcher-instructions').value='';await load();}catch(error){status(error.message);}
    });
    const onVisible=()=>{if(visible())load();else clearTimeout(timer);};
    for(const name of Object.keys(labels)){
      el('work-tab-'+name).addEventListener('click',()=>{
        if(confirming){status('Finish or cancel the current confirmation before changing status.');return;}
        view=name;viewInitialized=true;selectionShown=true;if(latestData)render(latestData);
      });
      el('work-tab-'+name).addEventListener('keydown',event=>{
        const names=Object.keys(labels),direction=event.key==='ArrowRight'?1:event.key==='ArrowLeft'?-1:0;
        if(!direction)return;event.preventDefault();const next=names[(names.indexOf(name)+direction+names.length)%names.length];
        el('work-tab-'+next).click();el('work-tab-'+next).focus();
      });
    }
    document.addEventListener('visibilitychange',onVisible);
    el('dispatcher-refresh').addEventListener('click',load);
    document.addEventListener('questlog-workflow-changed',load);
    new MutationObserver(onVisible).observe(panel,{attributes:true,attributeFilter:['class']});
    onVisible();
  };
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',start);else start();
})();
