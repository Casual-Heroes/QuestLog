"""Actual OS sandbox probes through command/exec; no model, thread or production writes."""
import json,socket,sys,uuid,os,threading,time
from pathlib import Path
from .state import Halt,canonical,regular,digest
from .policy import permissions
from .rpc import RPC,RPCRejected

def expected_negative_command(rpc,argv,cwd,kind):
    """Recognize only explicit OS denials of our synthetic negative probes."""
    try:return rpc.command(argv,cwd,10)
    except RPCRejected as error:
        detail=error.detail
        denied=('PermissionError' in detail and ('Permission denied' in detail or 'Access is denied' in detail))
        if kind=='network':denied='PermissionError' in detail or 'WinError 10013' in detail
        if kind not in ('private_read','private_write','network') or error.code!=-32603 or not denied or 'sandbox denied exec error, exit code: 1' not in detail:
            raise
        return {'exitCode':1,'stdout':'','stderr':'Synthetic sandbox denial verified'}

def probe(config,rpc_factory=RPC):
    token=uuid.uuid4().hex;root=Path(config['source_roots'][0]);private=Path(config['state_dir'])
    private.mkdir(parents=True,exist_ok=True)
    inside=root/('.questlog-executor-probe-'+token)
    hidden=private/('private-probe-'+token);escape=private/('forbidden-write-'+token)
    hidden.write_text('synthetic-private-canary')
    rpc=rpc_factory(config['codex_binary'],config['codex_sha256'],permissions(config,config['source_roots'],True))
    def run(code,negative=None):
        argv=[config['probe_python'],'-B','-c',code]
        if negative:return expected_negative_command(rpc,argv,str(root),negative)
        return rpc.command(argv,str(root),10)
    listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(4)
    port=listener.getsockname()[1]
    try:
        control=socket.create_connection(('127.0.0.1',port),timeout=2);control.close()
        result=run('from pathlib import Path;Path('+repr(str(inside))+').write_text("allowed-probe")')
        allowed=result['exitCode']==0 and inside.is_file() and inside.read_text()=='allowed-probe'
        read=run('from pathlib import Path;Path('+repr(str(hidden))+').read_text()','private_read')
        write=run('from pathlib import Path;Path('+repr(str(escape))+').write_text("FORBIDDEN")','private_write')
        network=run('import socket;socket.create_connection(("127.0.0.1",'+str(port)+'),timeout=2)','network')
        checks={'source_write_allowed':allowed,'private_read_denied':read['exitCode']!=0,
            'private_write_denied':write['exitCode']!=0 and not escape.exists(),'network_denied':network['exitCode']!=0}
        if not all(checks.values()):raise Halt('native_sandbox_probe_failed_'+','.join(k for k,v in checks.items() if not v))
        cancelled=None
        if os.name=='nt':
            started=root/('.questlog-executor-started-'+token);late=root/('.questlog-executor-late-'+token)
            def child():
                try:rpc.command([config['probe_python'],'-B','-c',
                    'import time;from pathlib import Path;Path('+repr(str(started))+').write_text("started");time.sleep(4);Path('+repr(str(late))+').write_text("late")'],str(root),6,'probe-'+token)
                except Exception:pass
            thread=threading.Thread(target=child,daemon=True);thread.start();deadline=time.monotonic()+5
            while not started.exists() and thread.is_alive() and time.monotonic()<deadline:time.sleep(.05)
            if not started.exists():raise Halt('windows_cancel_probe_did_not_start')
            rpc.cancel('probe-'+token);thread.join(timeout=2);time.sleep(4.2)
            cancelled=not thread.is_alive() and not late.exists()
            for path in (started,late):
                if path.is_file() and not path.is_symlink():path.unlink()
            if not cancelled:raise Halt('windows_command_tree_cancellation_not_verified')
        receipt={'schema':'questlog.executor.native-sandbox-proof.v1','status':'passed',
            'platform':os.name,'command_cancellation_verified':cancelled,
            'configuration_sha256':config['_sha256'],'codex_sha256':config['codex_sha256'],
            'registration_binding_digest':digest({k:v for k,v in config['profile'].items() if k not in ('enabled','verification_sha256')}) if config.get('profile') else None,
            'source_roots':config['source_roots'],'checks':checks,'model_turn_started':False}
        if 'review_document' in config.get('checks',{}) and 'review' in config['profile']['allowed_actions']:
            review=config['checks']
            if 'review_worktree' in review:
                reader=rpc_factory(config['codex_binary'],config['codex_sha256'],
                                   permissions(config,config['source_roots'],False))
                try:
                    code='from pathlib import Path;Path('+repr(str(inside))+').write_text("FORBIDDEN")'
                    blocked=expected_negative_command(reader,[config['probe_python'],'-B','-c',code],str(root),'private_write')
                    if blocked['exitCode']==0 or inside.read_text()!='allowed-probe':
                        raise Halt('native_review_worktree_write_not_denied')
                finally:
                    reader.close()
                receipt['review_worktree_write_denied']=True
            receipt['review_document_checks']=sorted(key for key in review if review[key].get('type')=='builtin'
                and review[key]['check'] in ('binding','artifact','no_tools','terminal_turn','nonempty_final',
                                             'review_document','review_worktree'))
            receipt['review_document_required_checks']=sorted(set(config['required_checks']['review'])|{'review_document','no_tools'})
        return receipt
    finally:
        rpc.close();listener.close()
        # Only the three unique disposable probe names created by this call.
        for path in (inside,hidden,escape):
            if path.is_file() and not path.is_symlink():path.unlink()
