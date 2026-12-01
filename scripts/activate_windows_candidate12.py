"""Owner-approved two-worker launcher bootstrap; exact registrations required."""
import argparse,hashlib,json,os,subprocess,sys,uuid
from pathlib import Path

ROLES={
 'ffxiv':('eae780be-d69d-49b8-91da-9d23d1a33e28','3998c1b4a6ecf3be348a17216583037811eab1068d97938dffbce2c047813ade','ce48564270e5607394315658d2d30fc3ca2e3ae95052c020a4165c7080b98983','b1ce44d7e04296af75d2a4a36e1b24ccd304d41c51ecadbc1f8309de6f288ad7'),
 'wow':('520cc8a3-2977-42c7-a9fe-0b65c044bc9d','8008470a84c3ae2044b941f9ec8ef281cf65a7c0aa5714e840a41e20fd8e381f','4cd7293835849dca75f0cad01da097bb411197203df327c35bc582c99947980f','d3a01f007d9f0d25fa6f540f9382250f8ada64619713b69363893ee6d08ec9fa')}
PYTHON=r'G:\OneDrive\MeldTools\migration_artifacts\addon-worker-20261115\runtime-venv\Scripts\python.exe'
CHILD=r'''
import sys,json,hashlib,sqlite3,subprocess
from pathlib import Path
runtime,config,pin,proofpin,binding,worker=sys.argv[1:]
sys.path.insert(0,runtime)
from questlog_executor.state import regular,Journal
from questlog_executor.policy import check_config
from questlog_executor.transport import Client,Signer,V1,WF
p=regular(config);raw=p.read_bytes()
assert hashlib.sha256(raw).hexdigest()==pin,'Configuration changed'
c=json.loads(raw);check_config(c,p)
proof=regular(c['sandbox_proof'])
assert hashlib.sha256(proof.read_bytes()).hexdigest()==proofpin,'Proof changed'
assert c['profile']['worker_id']==worker and c.get('windows_root_read') is True,'Profile changed'
# Inspect old and new execution journals read-only. Never clear/replay one.
states=[Path(c['state_dir']),Path.home()/'AppData/Local/QuestLogNativePreparation/20261116-candidate11'/p.parents[1].name/'state']
originals={
 'eae780be-d69d-49b8-91da-9d23d1a33e28':r'G:\OneDrive\MeldTools\migration_artifacts\ffxiv-native-executor-20261116-candidate02\ffxiv-config\config.json',
 '520cc8a3-2977-42c7-a9fe-0b65c044bc9d':r'G:\Projects\Alfador-WoW\native-config\20261116-candidate02\config.json'}
old=regular(originals[worker]);states.append(Path(json.loads(old.read_text(encoding='utf-8-sig'))['state_dir']))
for folder in states:
 dbpath=folder/'execution.sqlite3'
 if dbpath.exists():
  with sqlite3.connect(dbpath.as_uri()+'?mode=ro',uri=True) as db:
   row=db.execute("SELECT v FROM state WHERE k='active'").fetchone()
   if row and json.loads(row[0]) is not None:raise RuntimeError('Existing execution requires reconciliation')
contracts={version:json.loads(regular(c['contracts'][version]).read_text()) for version in (V1,WF)}
with_journal=Journal(Path(c['state_dir'])/'bootstrap-validation.sqlite3')
try:
 client=Client(c['profile'],Signer(c['signer'],c['profile']['public_key']),with_journal,contracts)
 reply,_=client.call('bootstrap-poll','poll',{})
 registered=reply['worker']
 assert registered['binding_digest']==binding and registered['verification_sha256']==proofpin,'Server A registration not promoted'
 assert not reply['tasks'],'Unexpected nonterminal tasks; reconcile before startup'
finally:with_journal.close()
# Existing launcher is a stop condition; installer also refuses replacement.
name='QuestLog Native Executor '+worker
inspect="$ErrorActionPreference='Stop'; $tasks=@(Get-ScheduledTask | Where-Object { $_.TaskName -eq '"+name+"'"
if worker=='eae780be-d69d-49b8-91da-9d23d1a33e28':inspect+=" -or $_.TaskName -match 'QuestLog.*(Addon|FFXIV)'"
inspect+=" }); if($tasks.Count -gt 0){exit 9}"
found=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',inspect],capture_output=True,timeout=30)
if found.returncode:raise RuntimeError('Existing scheduled worker requires reconciliation; nothing replaced')
subprocess.run([sys.executable,'-I','-B',str(Path(runtime)/'scripts/run_questlog_executor.py'),'install-launcher',
 '--config',str(p),'--sha256',pin,'--install','--confirm-registration-and-old-worker-stopped'],check=True,timeout=90)
print(json.dumps({'state':'launcher_installed_acceptance_pending','worker_id':worker,'config_sha256':pin}))
'''

def main():
 p=argparse.ArgumentParser();p.add_argument('--apply-approved-workers',required=True,action='store_true');p.parse_args()
 if os.name!='nt' or Path(os.environ['LOCALAPPDATA'])!=Path(r'C:\Users\Tom\AppData\Local'):raise RuntimeError('Registered Windows PC/Tom required')
 import ctypes
 if ctypes.windll.shell32.IsUserAnAdmin():raise RuntimeError('Use normal non-Administrator PowerShell')
 base=Path(os.environ['LOCALAPPDATA'])/'QuestLogNativePreparation/20261117-candidate12'
 report={'schema':'questlog.windows-worker.activation-result.v1','roles':{},'product_changes':False}
 for role,(worker,pin,proof,binding) in ROLES.items():
  result=subprocess.run([PYTHON,'-I','-B','-c',CHILD,str(base/role/'runtime'),str(base/role/'config/config.json'),pin,proof,binding,worker],capture_output=True,text=True,timeout=180)
  if result.returncode:
   # Preserve bounded fixed reason categories; never publish arbitrary stderr.
   combined=result.stderr+result.stdout
   reason='local_activation_failed_review_local_state'
   for text in ('Configuration changed','Proof changed','Profile changed','Existing execution requires reconciliation',
       'Server A registration not promoted','Unexpected nonterminal tasks; reconcile before startup',
       'Existing scheduled worker requires reconciliation; nothing replaced'):
    if text in combined:reason=text
   report['roles'][role]={'state':'blocked','reason':reason}
  else:
   report['roles'][role]=json.loads(result.stdout.strip().splitlines()[-1])
 out=base/'outbox';out.mkdir(exist_ok=True,parents=True)
 name='WINDOWS-CANDIDATE12-ACTIVATION-'+uuid.uuid4().hex+'.json';path=out/name
 with path.open('xb') as stream:stream.write((json.dumps(report,sort_keys=True,indent=2)+'\n').encode())
 subprocess.run(['scp','-F',r'C:\Users\Tom\.ssh\config',str(path),'chcmty:/home/fulldata/ServerHandoffs/inbox/'+name],check=True,timeout=60)
 pin=hashlib.sha256(path.read_bytes()).hexdigest()
 remote=subprocess.run(['ssh','-F',r'C:\Users\Tom\.ssh\config','chcmty','sha256sum -- /home/fulldata/ServerHandoffs/inbox/'+name],capture_output=True,text=True,check=True,timeout=30)
 if remote.stdout.split()[0]!=pin:raise RuntimeError('Activation report delivery not verified')
 print(json.dumps({'status':'activation_report_delivered','artifact':name,'sha256':pin,**report}))
if __name__=='__main__':main()
