"""Foreground/native service entrypoint; installations remain explicit owner actions."""
import argparse,json,time,sys
from pathlib import Path
from .state import Halt,Journal,regular,file_sha,canonical
from .policy import check_config
from .transport import Client,Signer,V1,WF,OP,RECEIPTS
from .engine import Engine
from .delivery import Delivery,AuthenticatedReceipts
from .preflight import probe

def main():
    p=argparse.ArgumentParser();p.add_argument('operation',choices=('preflight','run','status'))
    p.add_argument('--config',required=True,type=Path);p.add_argument('--sha256',required=True)
    p.add_argument('--seconds',type=int,default=300);a=p.parse_args()
    if file_sha(regular(a.config))!=a.sha256:raise Halt('approved_configuration_changed')
    config=json.loads(a.config.read_text());config['_sha256']=a.sha256;config['_config_path']=str(a.config);check_config(config,a.config)
    if a.operation=='preflight':
        receipt=probe(config);target=Path(config['sandbox_proof'])
        if target.exists():
            if json.loads(target.read_text())!=receipt:raise Halt('previous_probe_receipt_preserved')
        else:
            with target.open('xb') as stream:stream.write(canonical(receipt))
        print(json.dumps(receipt));return
    journal=Journal(Path(config['state_dir'])/'execution.sqlite3')
    try:
        if a.operation=='status':
            active=journal.get('active');print(json.dumps({'active_task_id':active['task']['id'] if active else None,
                'phase':active['phase'] if active else 'idle','source_write_or_deployment_authorized_by_status':False}));return
        if not 1<=a.seconds<=3600:raise Halt('bounded_run_window_required')
        proof=json.loads(regular(config['sandbox_proof']).read_text())
        if proof.get('status')!='passed' or proof.get('configuration_sha256')!=a.sha256 or proof.get('codex_sha256')!=config['codex_sha256'] or proof.get('source_roots')!=config['source_roots']:
            raise Halt('matched_native_sandbox_proof_required')
        if proof.get('checks')!={'source_write_allowed':True,'private_read_denied':True,'private_write_denied':True,'network_denied':True}:
            raise Halt('complete_native_sandbox_proof_required')
        if __import__('os').name=='nt' and proof.get('command_cancellation_verified') is not True:
            raise Halt('windows_command_cancellation_proof_required')
        contracts={version:json.loads(regular(config['contracts'][version]).read_text()) for version in (V1,WF)}
        if OP in config['contracts']:contracts[OP]=json.loads(regular(config['contracts'][OP]).read_text())
        if RECEIPTS in config['contracts']:contracts[RECEIPTS]=json.loads(regular(config['contracts'][RECEIPTS]).read_text())
        client=Client(config['profile'],Signer(config['signer'],config['profile']['public_key']),journal,contracts)
        files=Delivery(config['delivery'])
        engine=Engine(config,client,journal,sink=AuthenticatedReceipts(client,files) if RECEIPTS in contracts else files)
        until=time.monotonic()+a.seconds
        while time.monotonic()<until:
            try:state=engine.tick()
            except Halt as error:
                if str(error)!='worker_journal_busy':raise
                state='waiting_for_operator'
            print(json.dumps({'schema':'questlog.executor.status.v1','state':state}),flush=True)
            time.sleep(15 if state in ('idle','waiting_for_operator') else 1)
    finally:journal.close()

if __name__=='__main__':
    try:main()
    except (Exception,KeyboardInterrupt) as error:
        # No API bodies, private state, stdout, credentials or arbitrary model text.
        code=str(error) if isinstance(error,Halt) and len(str(error))<200 else type(error).__name__
        print(json.dumps({'schema':'questlog.executor.status.v1','state':'blocked','reason':code,
            'unknown_execution_must_be_reconciled':True}),flush=True);sys.exit(1)
