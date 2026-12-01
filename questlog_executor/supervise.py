"""Persistent native worker; transient transport failure never reruns an uncertain step."""
import argparse,json,subprocess,sys,time,os
from pathlib import Path
from .state import Journal,Halt,canonical,regular,file_sha

RETRY={'dispatcher_offline_reconcile','dispatcher_http_429','dispatcher_http_502','dispatcher_http_503','dispatcher_http_504'}

def main():
    p=argparse.ArgumentParser();p.add_argument('--config',type=Path,required=True);p.add_argument('--sha256',required=True)
    a=p.parse_args()
    if file_sha(regular(a.config))!=a.sha256:raise Halt('supervisor_configuration_changed')
    config=json.loads(a.config.read_text());root=Path(config['state_dir']);root.mkdir(parents=True,exist_ok=True)
    entry=Path(config['runtime_dir'])/'scripts/run_questlog_executor.py'
    receipt=root/'supervisor-status.json';journal=Journal(root/'supervisor.sqlite3')
    try:
        with journal.exclusive():
            while True:
                command=[sys.executable,'-I','-B',str(regular(entry)),'run','--config',str(a.config),'--sha256',a.sha256,'--seconds','300']
                child=subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                latest=None
                for raw in child.stdout:
                    if len(raw)>4096:continue
                    try:value=json.loads(raw)
                    except (ValueError,UnicodeError):continue
                    if value.get('state') not in ('idle','queued','claimed','running','completed','failed','cancelled','blocked','waiting_for_operator'):continue
                    latest={k:value[k] for k in ('schema','state','reason','unknown_execution_requires_reconciliation') if k in value}
                    temporary=receipt.with_suffix('.prepared');temporary.write_bytes(canonical(latest));os.replace(temporary,receipt)
                code=child.wait()
                if code and (latest or {}).get('reason') not in RETRY:
                    raise Halt('worker_halted_review_supervisor_status')
                # The child uses its durable journal on the next window. A
                # launch_intent can only reconcile; it never launches twice.
                time.sleep(30 if code else 1)
    finally:journal.close()

if __name__=='__main__':main()
