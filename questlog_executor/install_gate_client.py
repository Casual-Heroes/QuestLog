"""Pinned local client for the protected Linux installer. No command strings."""
import argparse,json,select,socket,sys,time
from .state import Halt,canonical

def run(endpoint,request,seconds=285,tick=None):
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as connection:
        connection.settimeout(5);connection.connect(endpoint);connection.sendall(canonical(request)+b'\n')
        started=last=time.monotonic();raw=b''
        while time.monotonic()-started<seconds:
            if tick:tick()
            if time.monotonic()-last>=1:connection.sendall(b'live\n');last=time.monotonic()
            if not select.select([connection],[],[],.2)[0]:continue
            block=connection.recv(4097-len(raw))
            if not block:raise Halt('protected_installer_disconnected_reconcile')
            raw+=block
            if len(raw)>4096:raise Halt('protected_installer_reply_limit')
            if raw.endswith(b'\n'):
                value=json.loads(raw)
                if value.get('ok') is not True:raise Halt('protected_installer_'+value.get('reason','failed'))
                return value['result']
        raise Halt('protected_installer_timeout_reconcile')

def main():
    p=argparse.ArgumentParser();p.add_argument('--socket',required=True);p.add_argument('--task-id',required=True)
    p.add_argument('--dispatch-id',required=True);p.add_argument('--artifact',required=True)
    p.add_argument('--operation',required=True,choices=('install','verify'));a=p.parse_args()
    print(json.dumps(run(a.socket,{'operation':a.operation,'task_id':a.task_id,
        'dispatch_id':a.dispatch_id,'artifact_path':a.artifact})))

if __name__=='__main__':main()
