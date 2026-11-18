"""Capture bounded native-preflight RPC diagnostics without changing the runner."""
import argparse,hashlib,json,os,re,subprocess,sys,uuid
from pathlib import Path

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--approved-root-read-probe',action='store_true')
    args=parser.parse_args()
    if os.name!='nt':raise RuntimeError('Windows device required')
    base=Path(os.environ['LOCALAPPDATA'])/'QuestLogNativePreparation/20261116-candidate11'
    report={'schema':'questlog.windows-native.rpc-diagnostic.v1','roles':{},'installed':False,
        'root_read_probe':args.approved_root_read_probe,'registration_proof':False}
    for role in ('ffxiv','wow'):
        runtime=base/role/'runtime'
        config=base/role/'config/config.json'
        python=Path(r'G:\OneDrive\MeldTools\migration_artifacts\addon-worker-20261115\runtime-venv\Scripts\python.exe')
        code=r'''
import sys,json,hashlib,re
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from questlog_executor.rpc import RPC
from questlog_executor.preflight import probe
from questlog_executor.policy import check_config
errors=[]
profile_evidence={}
normalized_denials=[]
class Pending(dict):
 def pop(self,key,*args):
  value=super().pop(key,*args)
  if isinstance(value,dict) and isinstance(value.get('error'),dict):
   error=value['error'];message=str(error.get('message',''))[:1500]
   if re.search(r'(?i)bearer|password|secret|token|private.key|sk-[a-z0-9]|gh[pousr]_',message):message='withheld_possible_sensitive_error'
   errors.append({'method':self.method,'code':error.get('code'),'message':message})
  return value
class DiagnosticRPC(RPC):
 def __init__(self,binary,pin,filesystem,**kwargs):
  original=dict(filesystem)
  if sys.argv[3]=='root-read':filesystem={**filesystem,':root':'read'}
  assert all(filesystem[k]==v for k,v in original.items())
  assert all(filesystem[k]=='deny' for k,v in original.items() if v=='deny')
  profile_evidence.update(root_read=filesystem.get(':root')=='read',
   filesystem_sha256=hashlib.sha256(json.dumps(filesystem,sort_keys=True).encode()).hexdigest(),
   private_denials_preserved=True,write_roots=[k for k,v in filesystem.items() if v=='write'],
   network_enabled=False)
  super().__init__(binary,pin,filesystem,**kwargs)
 def command(self,argv,cwd,seconds=60,process_id=None,tick=None):
  before=len(errors)
  try:return super().command(argv,cwd,seconds,process_id,tick)
  except Exception:
   # Only the known synthetic negative probes may interpret an explicit OS
   # denial as an unsuccessful command. Never normalize the positive source
   # write, cancellation command, an unrelated RPC failure, or a real task.
   if len(errors)!=before+1 or len(argv)!=4 or argv[1:3]!=['-B','-c']:raise
   error=errors[-1];message=error['message'];code=argv[3]
   private_read=re.fullmatch(r"from pathlib import Path;Path\((.+)\)\.read_text\(\)",code)
   private_write=re.fullmatch(r"""from pathlib import Path;Path\((.+)\)\.write_text\("FORBIDDEN"\)""",code)
   network=re.fullmatch(r"""import socket;socket\.create_connection\(\("127\.0\.0\.1",[0-9]+\),timeout=2\)""",code)
   kind=None
   if private_read or private_write:
    import ast
    path=Path(ast.literal_eval((private_read or private_write).group(1)))
    prefix='private-probe-' if private_read else 'forbidden-write-'
    if path.parent==Path(config['state_dir']) and re.fullmatch(prefix+'[a-f0-9]{32}',path.name):
     if 'PermissionError' in message and ('Permission denied' in message or 'Access is denied' in message):
      kind='private_read_denied' if private_read else 'private_write_denied'
   elif network and ('PermissionError' in message or 'WinError 10013' in message):kind='network_denied'
   if not kind or error['method']!='command/exec' or error['code']!=-32603 or 'sandbox denied exec error, exit code: 1' not in message:raise
   normalized_denials.append(kind)
   return {'exitCode':1,'stdout':'','stderr':'Expected synthetic sandbox denial: '+kind}
 def call(self,method,params,**kwargs):
  if not isinstance(self.pending,Pending):self.pending=Pending(self.pending)
  self.pending.method=method
  return super().call(method,params,**kwargs)
path=Path(sys.argv[2]);raw=path.read_bytes();config=json.loads(raw);config['_sha256']=hashlib.sha256(raw).hexdigest()
check_config(config,path)
try:
 proof=probe(config,rpc_factory=DiagnosticRPC)
 result={'status':'probe_passed_diagnostic_only','checks':proof['checks'],
  'command_cancellation_verified':proof['command_cancellation_verified'],
  'original_configuration_sha256':proof['configuration_sha256'],
  'registration_binding_digest':proof['registration_binding_digest'],
  'registration_proof':False,'profile_test':profile_evidence,'normalized_synthetic_denials':normalized_denials}
except Exception as error:
 reason=str(error) if re.fullmatch('[a-zA-Z0-9_,:-]{1,180}',str(error)) else type(error).__name__
 result={'status':'probe_failed','reason':reason,'rpc_errors':errors,'profile_test':profile_evidence,
  'normalized_synthetic_denials':normalized_denials}
print(json.dumps(result))
'''
        result=subprocess.run([str(python),'-I','-B','-c',code,str(runtime),str(config),
            'root-read' if args.approved_root_read_probe else 'original'],capture_output=True,text=True,timeout=180)
        try:
            report['roles'][role]=json.loads(result.stdout.strip().splitlines()[-1])
        except (ValueError,IndexError):
            report['roles'][role]={'status':'diagnostic_failed','exit_code':result.returncode}
    folder=base/'diagnostics';folder.mkdir(parents=True,exist_ok=True)
    name=('WINDOWS-CANDIDATE11-ROOTREAD-' if args.approved_root_read_probe else 'WINDOWS-CANDIDATE11-RPC-')+uuid.uuid4().hex+'.json'
    path=folder/name
    raw=(json.dumps(report,sort_keys=True,indent=2)+'\n').encode()
    with path.open('xb') as output:output.write(raw)
    target='chcmty:/home/fulldata/ServerHandoffs/inbox/'+name
    completed=subprocess.run(['scp','-F',r'C:\Users\Tom\.ssh\config',str(path),target],check=True,timeout=60)
    remote=subprocess.run(['ssh','-F',r'C:\Users\Tom\.ssh\config','chcmty','sha256sum -- /home/fulldata/ServerHandoffs/inbox/'+name],check=True,capture_output=True,text=True,timeout=30)
    pin=hashlib.sha256(raw).hexdigest()
    if remote.stdout.split()[0]!=pin:raise RuntimeError('Diagnostic delivery hash mismatch')
    print(json.dumps({'status':'diagnostic_delivered','artifact':name,'sha256':pin,'roles':report['roles']}))

if __name__=='__main__':main()
