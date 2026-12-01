"""Trusted Core controller supervisor; cannot execute packet commands."""
import hashlib,json,os,signal,subprocess,sys,time
from pathlib import Path

def main():
    root=Path(__file__).resolve().parent
    manifest=json.loads((root/'runtime-manifest.json').read_text())
    state=Path('/home/ryven/.local/state/alfador-dispatcher-server-b')
    halted=state/'supervisor-halted.json';child=None;stopping=False
    def stop(*_):
        nonlocal stopping
        stopping=True
        if child is not None and child.poll() is None:child.send_signal(signal.SIGINT)
    signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop)
    while not stopping and not halted.exists():
        for relative,pin in manifest.items():
            path=root/relative
            if path.is_symlink() or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=pin:
                halted.write_text(json.dumps({'state':'blocked','reason':'trusted_controller_source_changed'}));return
        child=subprocess.Popen(['/usr/bin/python3','-B',str(root/'run_worker.py'),'--max-seconds','300','--max-tasks','2'],
            cwd=root,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
        records=[]
        try:
            for line in child.stdout:
                if len(line)>8192:raise RuntimeError('bounded_controller_output_required')
                value=json.loads(line)
                if value.get('schema')!='alfador.dispatcher.local-run.v1':raise RuntimeError('unexpected_controller_output')
                records.append(value)
                if len(records)>100:raise RuntimeError('bounded_controller_output_required')
                print(json.dumps(value),flush=True)
            code=child.wait(timeout=20)
            if stopping:return
            if code or not records or any(v.get('status')=='blocked' for v in records):
                halted.write_text(json.dumps({'state':'blocked','reason':'controller_requires_review','at':int(time.time())}));return
        finally:
            if child.poll() is None:
                child.send_signal(signal.SIGINT)
                try:child.wait(timeout=15)
                except subprocess.TimeoutExpired:child.kill();child.wait()
        if not stopping:time.sleep(5)

if __name__=='__main__':main()
