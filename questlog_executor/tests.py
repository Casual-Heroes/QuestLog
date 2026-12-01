"""Actual subprocess checks + isolated real central state; model transport is synthetic."""
import copy,hashlib,json,subprocess,sys,tempfile,time,uuid
from pathlib import Path
from jsonschema import Draft202012Validator
from django.test import SimpleTestCase
from questlog_dispatcher import tests as dispatcher_fixture
from questlog_dispatcher import service as central,state as state,workflow,contracts,workflow_contracts
from .state import Journal,Halt,digest,file_sha,canonical
from .engine import Engine
from .transport import Client,V1,WF,OP,FIELDS

class ExecutorTests(SimpleTestCase):
    setUpBase=dispatcher_fixture.DispatcherTests.setUpBase
    db=dispatcher_fixture.DispatcherTests.db
    assignment=dispatcher_fixture.DispatcherTests.assignment
    op=dispatcher_fixture.DispatcherTests.op
    common=dispatcher_fixture.DispatcherTests.common
    pins=dispatcher_fixture.DispatcherTests.pins
    def setUp(self):
        dispatcher_fixture.DispatcherTests.setUp(self)
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        for name in ('source','private','runtime','procedures','delivered'):(self.root/name).mkdir()
        self.python=str(Path(sys.executable).resolve());self.commands=[];self.turns=[];self.fail_after=None;self.unknown=False;self.revoke_after_intent=False
        install=self.root/'procedures/install.py';install.write_text('from pathlib import Path\nPath("installed.txt").write_text("installed")\n')
        verify=self.root/'procedures/verify.py';verify.write_text('from pathlib import Path\nassert Path("installed.txt").read_text()=="installed"\n')
        def step(path):return {'argv':[self.python,'-B',str(path)],'cwd':str(self.root/'source'),
            'pins':{self.python:file_sha(self.python),str(path):file_sha(path)},'timeout_seconds':10}
        self.recipe={'action':'install','write_roots':[str(self.root/'source')],'steps':[step(install)]}
        self.worker={**self.worker,'worktree':str(self.root/'source'),'recipes':{'fixture-install':digest(self.recipe)}}
        with self.db() as db:central.register(db,self.worker,1)
        artifact=self.root/'source-input.json';artifact.write_text(json.dumps({'schema':'questlog.source-input.v1','source_files':{}}))
        pin=file_sha(artifact)
        self.config={'profile':self.worker,'codex_binary':self.python,'codex_sha256':file_sha(self.python),
            'source_roots':[str(self.root/'source')],'state_dir':str(self.root/'private'),'runtime_dir':str(self.root/'runtime'),
            'denied_paths':[],'artifacts':{pin:str(artifact)},'recipes':{'fixture-install':self.recipe},
            'checks':{'verify_install':{'steps':[step(verify)]}},'required_checks':{'install':['verify_install'],'review':['verify_install']},
            'sandbox_proof':str(self.root/'private/proof.json'),'_sha256':'d'*64}
        Path(self.config['sandbox_proof']).write_text(json.dumps({'status':'passed','configuration_sha256':'d'*64,'codex_sha256':file_sha(self.python)}))
        self.journal=Journal(self.root/'private/executor.sqlite');self.addCleanup(self.journal.close)
        case=self
        class LocalAuthority:
            profile=case.worker
            input_schema=contracts.openapi()['components']['schemas']['TaskInput']
            input_validator=Draft202012Validator({'$ref':'#/components/schemas/TaskInput','components':contracts.openapi()['components']})
            def call(self,label,operation,payload,version=V1):
                saved=case.journal.operation('test:'+version+':'+label,lambda:{'id':str(uuid.uuid4()),'operation':operation,'payload':payload})
                if saved['operation']!=operation or saved['payload']!=payload:raise Halt('test_operation_changed')
                with case.db() as db:
                    from questlog_dispatcher import operator_wait
                    value=(operator_wait.run if version==OP else workflow.run if version==WF else central.run)(db,case.worker['worker_id'],operation,saved['id'],payload)
                if operation=='procedure_step' and payload.get('phase')=='intent' and case.revoke_after_intent:
                    case.revoke_after_intent=False
                    with case.db() as db:
                        current=state.latest(db,'dispatcher_task',payload['task_id']);central.cancel(db,current['id'],current['revision'],1)
                if case.fail_after in (operation,operation+':'+str(payload.get('phase'))):case.fail_after=None;raise Halt('lost_reply_after_commit')
                return value,None
            def task(self,task):return Client.task(self,task)
            def live(self,task):
                payload={k:task[k] for k in ('lease_id','fence','artifact_sha256','instructions_digest','binding_digest')};payload['task_id']=task['id']
                value,_=self.call(str(uuid.uuid4()),'validate',payload)
                if value.get('execution_authorized') is not True:raise Halt('not_authorized')
                return time.monotonic()+10
        class Commands:
            profile='questlog_executor'
            def __init__(self,*args):pass
            def command(self,argv,cwd,seconds,process_id,tick=None):
                if tick:tick()
                case.commands.append(list(argv))
                done=subprocess.run(argv,cwd=cwd,capture_output=True,text=True,timeout=seconds)
                if case.unknown:case.unknown=False;raise Halt('command_response_lost')
                return {'exitCode':done.returncode,'stdout':done.stdout,'stderr':done.stderr}
            def close(self):pass
            def call(self,*args,**kwargs):raise AssertionError('Install must not fabricate a model turn')
        def sink(name,raw):
            target=case.root/'delivered'/name
            if target.exists():case.assertEqual(target.read_bytes(),raw)
            else:target.write_bytes(raw)
            return file_sha(target)
        self.runner=Engine(self.config,LocalAuthority(),self.journal,Commands,sink)
        self.command_rpc=Commands
    def install(self):
        value=self.assignment('install');value.update(artifact_sha256=next(iter(self.config['artifacts'])),
            recipe_id='fixture-install',recipe_sha256=digest(self.recipe),checks=['verify_install'])
        with self.db() as db:
            task=workflow.pending(db,value,1);task=workflow.approve(db,task['id'],task['revision'],1)
        return task
    def test_direct_https_timeout_uses_transient_offline_reconciliation(self):
        class TimeoutOpener:
            def open(self,*_args,**_kwargs):raise TimeoutError
        class TestSigner:
            def sign(self,_message):return b'x'*64
        client=Client(self.worker,TestSigner(),self.journal,
            {V1:contracts.openapi(),WF:workflow_contracts.openapi()},opener=TimeoutOpener())
        with self.assertRaisesRegex(Halt,'^dispatcher_offline_reconcile$'):
            client.call('timeout-regression','claim',{})

    def test_install_client_receives_only_its_actual_task_and_dispatch_identity(self):
        self.recipe['steps'][0]['argv']+=['--task-id','{task_id}','--dispatch-id','{dispatch_id}']
        self.worker['recipes']['fixture-install']=digest(self.recipe)
        with self.db() as db:central.register(db,self.worker,2)
        task=self.install();self.assertEqual(self.runner.tick(),'completed')
        with self.db() as db:finished=state.latest(db,'dispatcher_task',task['id'])
        argv=self.commands[0]
        self.assertEqual(argv[argv.index('--task-id')+1],task['id'])
        self.assertEqual(argv[argv.index('--dispatch-id')+1],finished['dispatch_id'])
        self.assertNotIn('{task_id}',argv);self.assertNotIn('{dispatch_id}',argv)

    def test_missing_edition_fails_before_reservation_without_stopping_worker(self):
        self.config['editions']={'Forever':[str(self.root/'source')]}
        task=self.install();self.assertEqual(self.runner.tick(),'failed')
        self.assertEqual(self.commands,[]);self.assertIsNone(self.journal.get('active'))
        with self.db() as db:failed=state.latest(db,'dispatcher_task',task['id'])
        self.assertEqual(failed['state'],'failed');self.assertIsNone(failed['dispatch_id']);self.assertIsNone(failed['turn_id'])
        self.assertIn('explicit_registered_edition_required',failed['last_report'])
        self.assertEqual(self.runner.tick(),'idle')
    def test_real_install_and_independent_verify_finish_without_fake_chat_turn(self):
        task=self.install();self.assertEqual(self.runner.tick(),'completed')
        self.assertEqual(len(self.commands),2);self.assertEqual((self.root/'source/installed.txt').read_text(),'installed')
        with self.db() as db:
            finished=state.latest(db,'dispatcher_task',task['id']);proc=state.latest(db,'dispatcher_procedure',task['id'])
            self.assertEqual(finished['state'],'completed');self.assertIsNone(finished['turn_id'])
            self.assertEqual(proc['verified_steps'],[0,1]);self.assertEqual(proc['state'],'completed')
        self.assertEqual(len(list((self.root/'delivered').glob('executor-result-*'))),1)
    def test_real_install_output_reaches_result_receipt_with_owner_restart_policy(self):
        script=self.root/'procedures/install.py'
        script.write_text(script.read_text()+"import json\nprint(json.dumps({'status':'installed_bytes_verified','restart_performed':False,'product':'desktop'}))\n")
        step=self.recipe['steps'][0];step['pins'][str(script)]=file_sha(script);step['public_result']='product-installation-v1'
        self.worker['recipes']['fixture-install']=digest(self.recipe)
        with self.db() as db:central.register(db,self.worker,2)
        task=self.install();self.assertEqual(self.runner.tick(),'completed')
        receipt=json.loads(next((self.root/'delivered').glob('executor-result-*')).read_text())
        findings=json.loads(receipt['findings']['text'])
        self.assertEqual(receipt['task_id'],task['id'])
        self.assertEqual(findings['restart_policy'],'owner_only')
        self.assertEqual(findings['installation_results']['0']['product'],'desktop')
        self.assertFalse(findings['installation_results']['0']['restart_performed'])
        self.assertEqual((self.root/'source/installed.txt').read_text(),'installed')

    def test_typed_installer_request_keeps_normal_checks_and_signed_results(self):
        import socket,threading
        from unittest.mock import patch
        from . import trusted_installer
        runtime=Path(__file__).resolve().parents[1];endpoint=str(self.root/'installer.sock')
        listener=socket.socket(socket.AF_UNIX);listener.bind(endpoint);listener.listen(1);listener.settimeout(3)
        self.addCleanup(listener.close);requests=[]
        def server():
            conn,_=listener.accept()
            with conn:
                raw=b''
                while not raw.endswith(b'\n'):raw+=conn.recv(1)
                request=json.loads(raw);requests.append(request)
                (self.root/'source/installed.txt').write_text('installed')
                value={'status':'installed_bytes_verified','product':'core','task_id':request['task_id'],
                    'archive_sha256':next(iter(self.config['artifacts'])),'restart_performed':False}
                conn.sendall(canonical({'ok':True,'result':value})+b'\n')
        thread=threading.Thread(target=server);thread.start()
        step={'transport':'protected-installer-v1','product':'core','socket':endpoint,'operation':'install',
            'cwd':str(self.root/'source'),'pins':{str(runtime/'questlog_executor'/n):file_sha(runtime/'questlog_executor'/n) for n in trusted_installer.MODULES},
            'timeout_seconds':10,'public_result':'product-installation-v1'}
        self.config['runtime_dir']=str(runtime);self.recipe['steps']=[step];self.worker['recipes']['fixture-install']=digest(self.recipe)
        with self.db() as db:central.register(db,self.worker,2)
        task=self.install()
        try:
            with patch.dict(trusted_installer.ENDPOINTS,{'core':endpoint}),patch.object(trusted_installer,'endpoint'):
                self.assertEqual(self.runner.tick(),'completed')
        finally:thread.join(timeout=4)
        self.assertEqual(len(self.commands),1) # The actual independent subprocess verifier still runs.
        self.assertEqual(requests[0]['task_id'],task['id'])
        self.assertEqual(set(requests[0]),{'operation','task_id','dispatch_id','artifact_path'})
        receipt=json.loads(next((self.root/'delivered').glob('executor-result-*')).read_text())
        self.assertEqual(receipt['task_id'],task['id']);self.assertIn('owner_only',receipt['findings']['text'])

    def test_missing_owner_approval_runs_no_process(self):
        value=self.assignment('install');value.update(artifact_sha256=next(iter(self.config['artifacts'])),
            recipe_id='fixture-install',recipe_sha256=digest(self.recipe),checks=['verify_install'])
        with self.db() as db:workflow.pending(db,value,1)
        self.assertEqual(self.runner.tick(),'idle');self.assertEqual(self.commands,[])
    def test_operator_wait_restart_resume_actual_install_and_return_to_worker_checks(self):
        from questlog_dispatcher import operator_wait
        self.recipe['steps'][0]['operator']='terminal'
        self.worker['recipes']['fixture-install']=digest(self.recipe)
        self.config['contracts']={OP:'synthetic-pinned-contract'}
        with self.db() as db:central.register(db,self.worker,2)
        task=self.install()
        self.assertEqual(self.runner.tick(),'waiting_for_operator');self.assertEqual(self.commands,[])
        self.assertEqual(self.runner.tick(),'waiting_for_operator');self.assertEqual(self.commands,[])
        with self.db() as db:
            current=state.latest(db,'dispatcher_task',task['id']);wait=operator_wait.get(db,task['id'])
            ready=operator_wait.resume(db,task['id'],current['revision'],wait['revision'],1)
        active=self.journal.get('active');task=ready['task'];common={**self.runner.common(task),'execution_id':active['execution_id']}
        value=self.runner.call('operator-test-begin','begin',common,OP);task=value['task']
        self.runner.step(task,active,self.recipe['steps'][0],0,self.recipe['write_roots'],True)
        self.runner.call(task['id']+':operator-complete:0','complete',common,OP)
        restarted=Engine(self.config,self.runner.client,self.journal,self.command_rpc,self.runner.sink)
        self.assertEqual(restarted.tick(),'completed')
        self.assertEqual(len(self.commands),2)
        self.assertEqual((self.root/'source/installed.txt').read_text(),'installed')
    def test_unknown_command_exit_never_reruns_step(self):
        task=self.install();self.unknown=True
        with self.assertRaises(Halt):self.runner.tick()
        self.assertTrue((self.root/'source/installed.txt').exists())
        with self.assertRaisesRegex(Halt,'uncertain_command'):self.runner.tick()
        self.assertEqual(len(self.commands),1)
        with self.assertRaises(Exception):self.op('claim')
    def test_lost_step_ack_replays_receipt_not_installer(self):
        task=self.install();self.fail_after='procedure_step'
        with self.assertRaises(Halt):self.runner.tick()
        # The lost acknowledgement was the intent, before any command launch.
        self.assertEqual(self.commands,[])
        self.assertEqual(self.runner.tick(),'completed')
        self.assertEqual(len(self.commands),2)
    def test_changed_procedure_binary_is_rejected_before_process(self):
        task=self.install();self.recipe['steps'][0]['pins'][self.python]='0'*64
        self.assertEqual(self.runner.tick(),'failed')
        self.assertEqual(self.commands,[])
        with self.db() as db:failed=state.latest(db,'dispatcher_task',task['id'])
        self.assertEqual(failed['state'],'failed');self.assertIsNone(failed['dispatch_id'])

    def test_known_failed_model_turn_reports_failure_and_releases_queue_without_replay(self):
        self.config['checks']['terminal']={'type':'builtin','check':'terminal_turn'}
        self.config['required_checks']['review']=['terminal']
        case=self;turns=[];starts=[]
        class FailedModel(self.command_rpc):
            def call(self,method,params,**kwargs):
                if method=='thread/resume':return {'thread':{'id':case.worker['chat_id']},'cwd':case.worker['worktree'],
                    'approvalPolicy':'never','activePermissionProfile':{'id':self.profile}}
                if method=='thread/read':return {'thread':{'id':case.worker['chat_id'],'status':{'type':'idle'}}}
                if method=='thread/turns/list':return {'data':turns}
                if method=='turn/start':
                    starts.append(params);turn={'id':str(uuid.uuid4()),'status':'failed','items':[{'type':'userMessage','content':params['input']}]}
                    turns.append(turn);return {'turn':{'id':turn['id']}}
                if method=='turn/interrupt':return {}
                raise AssertionError(method)
        self.runner.rpc_factory=FailedModel
        value=self.assignment('review');value.update(artifact_sha256=next(iter(self.config['artifacts'])),checks=['terminal'])
        with self.db() as db:task=central.create(db,value,1)
        self.assertEqual(self.runner.tick(),'failed');self.assertEqual(self.runner.tick(),'idle')
        self.assertEqual(len(starts),1);self.assertEqual(self.commands,[])
        with self.db() as db:self.assertEqual(state.latest(db,'dispatcher_task',task['id'])['state'],'failed')
        self.assertIsNone(self.journal.get('active'));self.assertIsNotNone(self.journal.get('failed:'+task['id']))

    def test_completed_long_findings_return_in_receipt_without_restarting_model(self):
        self.config['checks'].update(terminal={'type':'builtin','check':'terminal_turn'},result={'type':'builtin','check':'nonempty_final'})
        self.config['required_checks']['review']=['terminal','result']
        case=self;turns=[];starts=[];full='Verified source finding. '*90
        class Model(self.command_rpc):
            def call(self,method,params,**kwargs):
                if method=='thread/resume':return {'thread':{'id':case.worker['chat_id']},'cwd':case.worker['worktree'],
                    'approvalPolicy':'never','activePermissionProfile':{'id':self.profile}}
                if method=='thread/read':return {'thread':{'id':case.worker['chat_id'],'status':{'type':'idle'}}}
                if method=='thread/turns/list':return {'data':turns}
                if method=='turn/start':
                    starts.append(params);turn={'id':str(uuid.uuid4()),'status':'completed','items':[
                        {'type':'userMessage','content':params['input']},
                        {'type':'agentMessage','phase':'final_answer','text':json.dumps({'summary':full,'next_request':None,'artifact_path':None})}]}
                    turns.append(turn);return {'turn':{'id':turn['id']}}
                raise AssertionError(method)
        self.runner.rpc_factory=Model
        value=self.assignment('review');value.update(artifact_sha256=next(iter(self.config['artifacts'])),checks=['terminal','result'])
        with self.db() as db:task=central.create(db,value,1)
        self.assertEqual(self.runner.tick(),'completed');self.assertEqual(len(starts),1)
        result=json.loads(next((self.root/'delivered').glob('executor-result-*.json')).read_text())
        self.assertEqual(result['findings']['text'],full.strip())
        self.assertFalse(result['findings']['truncated'])
        with self.db() as db:
            finished=state.latest(db,'dispatcher_task',task['id'])
            self.assertLessEqual(len(finished['last_report']),1200)
            self.assertIn('Shortened',finished['last_report'])

    def test_lost_verified_receipt_does_not_repeat_real_install_command(self):
        self.install();self.fail_after='procedure_step:verified'
        with self.assertRaises(Halt):self.runner.tick()
        self.assertEqual(len(self.commands),1)
        self.assertEqual(self.runner.tick(),'completed');self.assertEqual(len(self.commands),2)

    def test_revoke_between_intent_ack_and_command_start_launches_nothing(self):
        self.install();self.revoke_after_intent=True
        with self.assertRaises(Exception):self.runner.tick()
        self.assertEqual(self.commands,[]);self.assertFalse((self.root/'source/installed.txt').exists())
    def test_known_failed_independent_check_reports_failure_not_completion(self):
        self.install()
        check=Path(self.config['checks']['verify_install']['steps'][0]['argv'][2])
        check.write_text('raise SystemExit(7)\n')
        self.config['checks']['verify_install']['steps'][0]['pins'][str(check)]=file_sha(check)
        self.assertEqual(self.runner.tick(),'failed');self.assertEqual(len(self.commands),2)
        with self.db() as db:
            tasks=state.all_latest(db,'dispatcher_task');self.assertEqual(tasks[-1]['state'],'failed')

    def test_procedure_cannot_finish_without_all_steps_or_via_legacy_fake_turn(self):
        task=self.install();claimed=self.op('claim')['task'];reserved=self.op('reserve_dispatch',self.pins(claimed))['task']
        identity=str(uuid.uuid4());payload={**self.common(reserved),'execution_id':identity,'recipe_sha256':reserved['recipe_sha256'],'step_count':2}
        value=self.runner.call('manual-start','procedure_started',payload,WF);running=value['execution_task']
        self.assertIsNone(running['turn_id'])
        from questlog_handoff_reviews.store import Rejected
        evidence={'checks':{'verify_install':'passed'},'artifacts':[{'name':'fixture.json','sha256':'a'*64}],'summary':'Fixture checks.'}
        with self.assertRaises(Rejected):self.runner.call('bad-complete','procedure_report',
            {**self.common(running),'execution_id':identity,'status':'completed','summary':'Incomplete.','evidence':evidence},WF)
        with self.assertRaises(Rejected):self.op('report',{**self.common(running),'status':'failed','summary':'Do not release an unknown procedure.','evidence':None})
        with self.assertRaises(Rejected):self.op('reconcile',{**self.common(running),'dispatch_id':running['dispatch_id'],
            'chat_id':running['chat_id'],'turn_id':'not-a-real-chat-turn','resolution':'completed','evidence':evidence})

    def test_recording_late_step_receipt_does_not_restore_revoked_authority(self):
        task=self.install();claimed=self.op('claim')['task'];reserved=self.op('reserve_dispatch',self.pins(claimed))['task']
        identity=str(uuid.uuid4());common={**self.common(reserved),'execution_id':identity}
        self.runner.call('late-start','procedure_started',{**common,'recipe_sha256':reserved['recipe_sha256'],'step_count':1},WF)
        self.runner.call('late-intent','procedure_step',{**common,'index':0,'phase':'intent','receipt_sha256':None},WF)
        with self.db() as db:
            current=state.latest(db,'dispatcher_task',task['id']);central.cancel(db,current['id'],current['revision'],1)
        receipt=self.runner.call('late-resolve','procedure_resolve',{**common,'index':0,'phase':'verified','receipt_sha256':'b'*64},WF)
        self.assertFalse(receipt['execution_authorized']);self.assertEqual(receipt['execution_task']['authorized_until'],0)
        with self.assertRaises(Exception):self.runner.call('late-resume','procedure_resume',common,WF)

    def test_complete_develop_reject_revise_approve_install_cycle(self):
        # Real central state and verifier/installer processes. Only Codex model
        # generation is synthetic; no live model or production acceptance claim.
        product=self.root/'product';product.mkdir()
        self.recipe['write_roots']=[str(product)]
        self.recipe['steps'][0]['cwd']=str(product)
        self.config['checks']['verify_install']['steps'][0]['cwd']=str(product)
        verifier=self.root/'procedures/source_check.py';verifier.write_text('from pathlib import Path\nassert Path("source.txt").read_text()=="after"\n')
        source=self.root/'source/source.txt';source.write_text('before')
        self.config['checks']['verify_source']={'steps':[{'argv':[self.python,'-B',str(verifier)],'cwd':str(source.parent),
            'pins':{self.python:file_sha(self.python),str(verifier):file_sha(verifier)},'timeout_seconds':10}]}
        self.config['required_checks'].update(implement=['verify_source'],review=['verify_source'])
        self.worker['recipes']={'fixture-install':digest(self.recipe)}
        self.config['profile']=self.worker;self.runner.profile=self.worker;self.runner.client.profile=self.worker
        with self.db() as db:central.register(db,self.worker,2)
        artifact=Path(next(iter(self.config['artifacts'].values())))
        artifact.write_text(json.dumps({'schema':'questlog.source-input.v1','source_files':{str(source):file_sha(source)}}))
        self.config['artifacts']={file_sha(artifact):str(artifact)}
        case=self;turns=[]
        class ModelAndCommands(self.command_rpc):
            def call(self,method,params,**kwargs):
                if method=='thread/resume':return {'thread':{'id':case.worker['chat_id']},'cwd':case.worker['worktree'],
                    'approvalPolicy':'never','activePermissionProfile':{'id':self.profile}}
                if method=='thread/read':return {'thread':{'id':case.worker['chat_id'],'status':{'type':'idle'}}}
                if method=='thread/turns/list':return {'data':turns}
                if method=='turn/start':
                    task=case.journal.get('active')['task'];planning=case.journal.get('planning:'+task['id'])
                    if planning:
                        candidate={key:planning['original'][key] for key in FIELDS}
                        candidate['deployment']=copy.deepcopy(candidate['deployment'])
                        candidate['deployment']['rollback_steps']='Reviewed rollback and independent verification.'
                    else:
                        source.write_text('after')
                        candidate=case.assignment('install',dependencies=[task['id']])
                        candidate.update(artifact_sha256=file_sha(artifact),recipe_id='fixture-install',
                            recipe_sha256=digest(case.recipe),checks=['verify_install'])
                    turn={'id':str(uuid.uuid4()),'status':'completed','items':[{'type':'userMessage','content':params['input']},
                        {'type':'agentMessage','phase':'final_answer','text':json.dumps({'summary':'Fixture task.',
                            'next_request':candidate,'artifact_path':None})}]}
                    turns.insert(0,turn);return {'turn':{'id':turn['id']}}
                raise AssertionError(method)
        self.runner.rpc_factory=ModelAndCommands
        candidate=self.assignment('implement');candidate.update(artifact_sha256=file_sha(artifact),checks=['verify_source'])
        with self.db() as db:
            development=workflow.pending(db,candidate,1);workflow.approve(db,development['id'],development['revision'],1)
        self.assertEqual(self.runner.tick(),'completed');self.assertFalse((product/'installed.txt').exists())
        with self.db() as db:
            completed=state.latest(db,'dispatcher_task',development['id'])
            self.assertEqual(completed['last_report'],'Fixture task.')
            self.assertEqual(completed['evidence']['summary'],'Fixture task.')
            request=next(t for t in state.all_latest(db,'dispatcher_task') if t['action']=='install')
            self.assertEqual(request['state'],'pending_approval')
            workflow.reject(db,request['id'],request['revision'],1,'Document the rollback verification.')
        self.assertEqual(self.runner.tick(),'completed');self.assertFalse((product/'installed.txt').exists())
        with self.db() as db:
            replacement=state.latest(db,'dispatcher_task',workflow.metadata(db,request['id'])['replacement_task_id'])
            self.assertEqual(replacement['state'],'pending_approval');self.assertIsNone(replacement['authorized_until'])
            workflow.approve(db,replacement['id'],replacement['revision'],1)
        self.assertEqual(self.runner.tick(),'completed');self.assertEqual((product/'installed.txt').read_text(),'installed')
        with self.db() as db:
            installed=state.latest(db,'dispatcher_task',replacement['id'])
            self.assertEqual(installed['state'],'completed');self.assertIsNone(installed['turn_id'])
