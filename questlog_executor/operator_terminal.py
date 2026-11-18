"""Owner-run local terminal entrypoint. Never started by a scheduled worker.

sudo authenticates to the terminal, before fresh server validation. No password
is read by Python or sent to QuestLog. The protected helper kills root children
when live validation stops. Unknown exits are retained, never retried.
"""
import argparse,json,os,subprocess,sys,threading,time
from pathlib import Path
from .state import Halt,Journal,regular,file_sha,digest,canonical
from .policy import check_config,procedure
from .transport import Client,Signer,V1,WF,OP,RECEIPTS
from .engine import Engine
from .delivery import Delivery,AuthenticatedReceipts

class ElevatedCommand:
    def __init__(self,helper,pin):self.helper=helper;self.pin=pin;self.child=None
    def command(self,argv,cwd,seconds,process_id,tick):
        from .operator_command import protected
        protected(self.helper,self.pin)
        # These literal privileged tools and helper must not be user-writable.
        for path in ('/usr/bin/sudo','/usr/bin/python3'):protected(str(Path(path).resolve()))
        self.child=subprocess.Popen(['/usr/bin/sudo','-n','--','/usr/bin/python3','-I','-B',self.helper],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
        step=self.step
        spec={'argv':argv,'cwd':cwd,'pins':step['pins'],'timeout_seconds':seconds}
        self.child.stdin.write(canonical(spec)+b'\n');self.child.stdin.flush()
        output=[]
        def read():output.append(self.child.stdout.read(4097))
        thread=threading.Thread(target=read,daemon=True);thread.start()
        try:
            started=time.monotonic()
            while thread.is_alive():
                tick()
                if time.monotonic()-started>seconds+10:raise Halt('operator_helper_timeout')
                self.child.stdin.write(b'live\n');self.child.stdin.flush();thread.join(1)
            self.child.wait(timeout=5)
            raw=output[0] if output else b''
            if len(raw)>4096:raise Halt('operator_helper_reply_too_large')
            value=json.loads(raw)
            fields={'exitCode','reason','stdout_sha256','stderr_sha256','stdout_bytes','stderr_bytes'}
            if set(value)!=fields or type(value['exitCode']) is not int:raise Halt('operator_helper_failed')
            return {'exitCode':value['exitCode'],'stdout':canonical(value).decode(),'stderr':''}
        finally:self.close()
    def cancel(self,*args):
        if self.child and self.child.stdin and not self.child.stdin.closed:self.child.stdin.close()
    def call(self,*args,**kwargs):self.cancel()
    def close(self):
        self.cancel()
        if self.child:
            try:self.child.wait(timeout=8)
            except subprocess.TimeoutExpired:raise Halt('operator_helper_exit_unknown_do_not_retry')
            self.child.stdout.close()

def main():
    p=argparse.ArgumentParser();p.add_argument('--config',type=Path,required=True);p.add_argument('--sha256',required=True)
    p.add_argument('--task-id',required=True);a=p.parse_args()
    if not sys.stdin.isatty():raise Halt('interactive_owner_terminal_required')
    if file_sha(regular(a.config))!=a.sha256:raise Halt('approved_configuration_changed')
    config=json.loads(a.config.read_text());config['_sha256']=a.sha256;check_config(config,a.config)
    proof=json.loads(regular(config['sandbox_proof']).read_text())
    if proof.get('status')!='passed' or proof.get('configuration_sha256')!=a.sha256 or proof.get('codex_sha256')!=config['codex_sha256'] or proof.get('source_roots')!=config['source_roots']:
        raise Halt('matched_native_sandbox_proof_required')
    if proof.get('checks')!={'source_write_allowed':True,'private_read_denied':True,'private_write_denied':True,'network_denied':True}:
        raise Halt('complete_native_sandbox_proof_required')
    if os.name=='nt' and proof.get('command_cancellation_verified') is not True:
        raise Halt('windows_command_cancellation_proof_required')
    if OP not in config['contracts']:raise Halt('operator_contract_not_installed')
    journal=Journal(Path(config['state_dir'])/'execution.sqlite3')
    try:
        with journal.exclusive():
            active=journal.get('active')
            if not active or active['task']['id']!=a.task_id or active['phase']!='operator_wait':raise Halt('exact_waiting_local_task_required')
            documents={v:json.loads(regular(config['contracts'][v]).read_text()) for v in (V1,WF,OP)}
            if RECEIPTS in config['contracts']:documents[RECEIPTS]=json.loads(regular(config['contracts'][RECEIPTS]).read_text())
            client=Client(config['profile'],Signer(config['signer'],config['profile']['public_key']),journal,documents)
            files=Delivery(config['delivery'])
            engine=Engine(config,client,journal,sink=AuthenticatedReceipts(client,files) if RECEIPTS in documents else files)
            status=engine.call(str(__import__('uuid').uuid4()),'status',{'task_id':a.task_id},OP)
            task=client.task(status['task']);wait=status['operator_wait'];recipe=procedure(config,task)
            if not wait or wait['state']!='released':raise Halt('approve_exact_operator_resume_in_admin_first')
            step=recipe['steps'][wait['index']]
            if digest(step)!=wait['step_sha256']:raise Halt('operator_step_changed')
            if active.get('step',{}).get('index')==wait['index'] and active['step']['phase'] in ('launch_intent','result'):
                raise Halt('unknown_operator_result_requires_reconciliation_not_retry')
            if step.get('operator')=='sudo':
                if os.name=='nt':raise Halt('sudo_is_linux_only')
                helper=config.get('operator_helper',{})
                from .operator_command import protected
                protected(helper['path'],helper['sha256'])
                # Password stays with sudo on the human terminal. Human wait
                # has no task timeout; no privileged command exists yet.
                subprocess.run(['/usr/bin/sudo','-v'],check=True)
                rpc=ElevatedCommand(helper['path'],helper['sha256']);rpc.step=step
                engine.rpc=lambda *args,**kwargs:rpc
            elif step.get('operator')!='terminal':raise Halt('registered_operator_step_required')
            value=engine.call(task['id']+':operator-begin:'+str(wait['index'])+':'+str(wait['revision']),
                'begin',{**engine.common(task),'execution_id':active['execution_id']},OP)
            task=client.task(value['task']);active['task']=task;journal.put('active',active)
            try:engine.step(task,active,step,wait['index'],recipe['write_roots'],True)
            except Halt:
                if active.get('step',{}).get('phase')=='failed':
                    engine.call(task['id']+':operator-complete:'+str(wait['index']),
                        'complete',{**engine.common(task),'execution_id':active['execution_id']},OP)
                    engine.proc(task,active,'procedure_report',{'status':'failed','summary':'Operator command failed. Exit receipt retained; no automatic retry.','evidence':None})
                raise
            result=engine.call(task['id']+':operator-complete:'+str(wait['index']),
                'complete',{**engine.common(task),'execution_id':active['execution_id']},OP)
            active['task']=result['task'];journal.put('active',active)
            print(json.dumps({'status':'operator_step_verified','task_id':task['id'],
                'step_index':wait['index'],'whole_task_completed':False,'worker_will_run_remaining_checks':True}))
    finally:journal.close()
