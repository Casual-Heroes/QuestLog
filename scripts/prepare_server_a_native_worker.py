"""Prepare one dedicated Server A review worker; never register or start it."""
import hashlib,json,os,sys,uuid
from pathlib import Path
ROOT=Path('/srv/ch-webserver');BASE=ROOT/'runtime_data/server-a-native-bootstrap'
RUNTIME=BASE/'runtime';SOURCE=ROOT/'.worktrees/server-a-dispatcher'
PRIVATE=Path('/home/fulldata/.local/state/questlog-native-executor/server-a-candidate11')
STATE=Path('/home/fulldata/.local/state/questlog-native-executor/server-a-candidate11-execution')
sys.path.insert(0,str(RUNTIME))
from questlog_executor.state import canonical,file_sha,regular
from questlog_executor.policy import permissions,check_config
from questlog_executor.rpc import RPC
from questlog_executor.preflight import probe
from questlog_executor.transport import V1,WF,OP,RECEIPTS

class SetupRPC(RPC):
    METHODS=RPC.METHODS|{'thread/start','thread/list'}
    def call(self,method,params,**kwargs):
        class Pending(dict):
            def pop(this,key,*args):
                value=super(Pending,this).pop(key,*args)
                if method=='thread/start' and 'error' in value:
                    message=str(value['error'].get('message',''))[:1000]
                    import re
                    if re.search(r'(?i)password|bearer|token|secret|private.key',message):message='withheld_sensitive_error'
                    print(json.dumps({'thread_setup_error':message}),flush=True)
                return value
        self.pending=Pending(self.pending)
        return super().call(method,params,**kwargs)

def main():
    if (BASE/'config/config.json').exists():raise RuntimeError('Existing prepared configuration preserved')
    PRIVATE.mkdir(mode=0o700,parents=True,exist_ok=True)
    if any(p.is_symlink() for p in (PRIVATE,*PRIVATE.parents)):raise RuntimeError('Linked private state refused')
    if PRIVATE.stat().st_mode & 0o077:raise RuntimeError('Private directory must be owner-only')
    key=PRIVATE/'worker.pem'
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding,PrivateFormat,PublicFormat,NoEncryption,load_pem_private_key
    if not key.exists():
        signing=Ed25519PrivateKey.generate()
        fd=os.open(key,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,'wb') as f:f.write(signing.private_bytes(Encoding.PEM,PrivateFormat.PKCS8,NoEncryption()))
    signing=load_pem_private_key(regular(key).read_bytes(),password=None)
    binary=BASE/'bin/codex';pin='c147ac3b289a23d0ecfeef646be5dd2b0cc892bf78f0b215311dc6ad6e85b33e'
    assert file_sha(binary)==pin
    denied=[str(PRIVATE),'/etc/casual-heroes','/srv/ch-webserver/.env','/srv/ch-webserver/.aws']
    skeleton={'codex_binary':str(binary),'source_roots':[str(SOURCE)],'runtime_dir':str(RUNTIME),
        'state_dir':str(STATE),'private_roots':[str(PRIVATE)],'denied_paths':denied}
    identity=BASE/'identity.json'
    if identity.exists():profile=json.loads(identity.read_text())
    else:
        intent=BASE/'thread-creation-intent.json'
        if not intent.exists():intent.write_bytes(canonical({'worker_id':str(uuid.uuid4()),'device_id':str(uuid.uuid4()),'lock_id':str(uuid.uuid4())}))
        ids=json.loads(intent.read_text())
        rpc=SetupRPC(str(binary),pin,permissions(skeleton,[str(SOURCE)],True))
        try:
            previous=rpc.call('thread/list',{'cwd':str(SOURCE),'limit':20})
            if previous.get('nextCursor') or any(t.get('cwd')==str(SOURCE) for t in previous.get('data',[])):
                raise RuntimeError('Existing matching thread requires reconciliation')
        finally:rpc.close()
        # Bootstrap code is an operator preparation helper, outside model roots;
        # the installed execution RPC's method allowlist remains unchanged.
        import importlib.util
        spec=importlib.util.spec_from_file_location('questlog_executor.bootstrap',ROOT/'questlog_executor/bootstrap.py')
        bootstrap=importlib.util.module_from_spec(spec);spec.loader.exec_module(bootstrap)
        thread=bootstrap.durable_thread({**skeleton,'codex_sha256':pin},BASE/'thread-bootstrap-state.json')['thread_id']
        profile={**ids,'team':'server_a','repository':str(ROOT),'worktree':str(SOURCE),'chat_id':thread,
            'public_key':signing.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw).hex(),
            'allowed_actions':['review'],'recipes':{},'enabled':True,'verification_sha256':None}
        with identity.open('xb') as f:f.write(canonical(profile))
    state=STATE;state.mkdir(mode=0o700,exist_ok=True)
    artifact=BASE/'server-a-canary.txt'
    if not artifact.exists():artifact.write_text('SERVER_A_NATIVE_READONLY_CANARY_20261117\n')
    checks={name:{'type':'builtin','check':kind} for name,kind in
        [('binding','binding'),('artifact','artifact'),('terminal','terminal_turn'),('result','nonempty_final'),('no_tools','no_tools')]}
    config={**skeleton,'profile':profile,'codex_sha256':pin,'probe_python':'/usr/bin/python3',
        'signer':{'path':str(key),'format':'pem'},'checks':checks,'required_checks':{'review':list(checks)},'recipes':{},
        'artifacts':{file_sha(artifact):str(artifact)},'proposal_targets':[profile['worker_id']],
        'sandbox_proof':str(state/'native-sandbox-proof.json'),
        'runtime_manifest':{str(p):file_sha(p) for p in [*sorted((RUNTIME/'questlog_executor').glob('*.py')),
           *sorted((RUNTIME/'contracts').glob('*.json')),RUNTIME/'scripts/run_questlog_executor.py',RUNTIME/'scripts/supervise_questlog_executor.py']},
        'contracts':{v:str(RUNTIME/'contracts'/name) for v,name in [(V1,'dispatcher.openapi.json'),(WF,'workflow.openapi.json'),(OP,'operator.openapi.json'),(RECEIPTS,'receipt.openapi.json')]},
        'delivery':{'spool':str(state/'outbox')}}
    output=BASE/'config';check_config(config,output/'config.json');output.mkdir(mode=0o700,exist_ok=False)
    (output/'config.json').write_bytes(canonical(config));(output/'registration.json').write_bytes(canonical(profile))
    config['_sha256']=file_sha(output/'config.json')
    proof=probe(config)
    (state/'native-sandbox-proof.json').write_bytes(canonical(proof))
    (output/'proof.json').write_bytes(canonical(proof))
    print(json.dumps({'status':'prepared_native_proof_passed_not_registered','worker_id':profile['worker_id'],'thread_id':profile['chat_id'],
       'config_sha256':config['_sha256'],'registration_sha256':file_sha(output/'registration.json'),'proof_sha256':file_sha(output/'proof.json'),
       'checks':proof['checks'],'service_started':False}))
if __name__=='__main__':main()
