"""Retire an idle legacy FFXIV launcher; prepare Desktop's existing identity."""
import argparse,hashlib,json,os,re,sqlite3,subprocess,sys,uuid,zipfile
from pathlib import Path
PYTHON=r'G:\OneDrive\MeldTools\migration_artifacts\addon-worker-20261115\runtime-venv\Scripts\python.exe'
DESKTOP=r'''
import json,sys,hashlib,copy
from pathlib import Path
base=Path(sys.argv[1]);runtime=base/'ffxiv/runtime';sys.path.insert(0,str(runtime))
from questlog_executor.state import canonical,file_sha,regular
from questlog_executor.policy import check_config
from questlog_executor.transport import Signer
from questlog_executor.preflight import probe
original=base/'ffxiv/config/config.json'
assert file_sha(original)=='3998c1b4a6ecf3be348a17216583037811eab1068d97938dffbce2c047813ade'
c=copy.deepcopy(json.loads(original.read_text()))
private=Path.home()/'AppData/Local/QuestLogDesktopWorker'
profile=json.loads(regular(private/'registration.json').read_text())
assert profile['worker_id']=='dc35a511-4fd2-44a8-bc44-982e1ac947ff' and profile['chat_id']=='01a1df7a-c9ff-7693-b89d-e899b151c864'
profile.update(allowed_actions=['review'],recipes={},verification_sha256=None)
output=base/'desktop/config';state=base/'desktop/state';inputs=base/'desktop/inputs'
if (output/'config.json').exists():
 c=json.loads((output/'config.json').read_text())
else:
 inputs.mkdir(parents=True,exist_ok=True)
 artifact=inputs/'canary.txt'
 if not artifact.exists():artifact.write_text('DESKTOP_NATIVE_READONLY_CANARY_20261117\n')
 c.update(profile=profile,state_dir=str(state),sandbox_proof=str(state/'native-sandbox-proof.json'),
   source_roots=[profile['worktree']],editions=None,recipes={},artifacts={file_sha(artifact):str(artifact)},
   proposal_targets=[profile['worker_id']],signer={'path':str(private/'signing-key.dpapi'),'format':'dpapi_pkcs8'})
 c['private_roots']=list(dict.fromkeys([*c.get('private_roots',[]),str(private)]))
 c['denied_paths']=list(dict.fromkeys([*c['denied_paths'],str(private)]))
 checks={name:{'type':'builtin','check':kind} for name,kind in [('binding','binding'),('artifact','artifact'),('terminal','terminal_turn'),('result','nonempty_final'),('no_tools','no_tools')]}
 c['checks']=checks;c['required_checks']={'review':list(checks)}
 c['delivery'].update(spool=str(state/'outbox'),publisher='Windows Desktop',recipient='windows-desktop')
 check_config(c,output/'config.json');Signer(c['signer'],profile['public_key']).sign(b'questlog-desktop-native-possession.v1')
 output.mkdir(parents=True,exist_ok=False);state.mkdir(parents=True,exist_ok=True)
 (output/'config.json').write_bytes(canonical(c));(output/'registration.json').write_bytes(canonical(profile))
path=output/'config.json';check_config(c,path);c['_sha256']=file_sha(path)
proof=probe(c);(state/'native-sandbox-proof.json').write_bytes(canonical(proof));(output/'proof.json').write_bytes(canonical(proof))
print(json.dumps({'state':'desktop_native_prepared_not_registered','config_path':str(path),'config_sha256':file_sha(path),
 'registration_sha256':file_sha(output/'registration.json'),'proof_sha256':file_sha(output/'proof.json'),'checks':proof['checks'],'cancellation':proof['command_cancellation_verified']}))
'''

def main():
 p=argparse.ArgumentParser();p.add_argument('--apply-ffxiv-and-prepare-desktop',required=True,action='store_true');p.add_argument('--ffxiv-only',action='store_true');args=p.parse_args()
 if os.name!='nt' or Path(os.environ['LOCALAPPDATA'])!=Path(r'C:\Users\Tom\AppData\Local'):raise RuntimeError('Registered Windows PC/Tom required')
 import ctypes
 if ctypes.windll.shell32.IsUserAnAdmin():raise RuntimeError('Normal non-Administrator PowerShell required')
 base=Path(os.environ['LOCALAPPDATA'])/'QuestLogNativePreparation/20261117-candidate12'
 out=base/'outbox';out.mkdir(parents=True,exist_ok=True)
 report={'schema':'questlog.windows-bootstrap.remaining.v1','roles':{},'product_changes':False}
 try:
  legacy=Path(os.environ['LOCALAPPDATA'])/'Alfador/AddonDispatcherDevelopment/operations.sqlite'
  if legacy.exists():
   with sqlite3.connect(legacy.as_uri()+'?mode=ro',uri=True) as db:
    r=db.execute("SELECT value FROM values_table WHERE key='active'").fetchone()
    if r and json.loads(r[0]) is not None:raise RuntimeError('Legacy FFXIV journal has active execution; retained')
  backup=out/'QuestLog-Addon-Worker-before-candidate12.xml'
  ps="$ErrorActionPreference='Stop'; $name='QuestLog Addon Worker'; $t=Get-ScheduledTask -TaskName $name -TaskPath '\\'; "
  ps+="if($t.State -eq 'Running'){throw 'Legacy task running; retained'}; if([string]$t.Principal.RunLevel -ne 'Limited' -or [string]$t.Principal.LogonType -ne 'Interactive'){throw 'Legacy principal changed'}; "
  ps+="if(@($t.Actions).Count -ne 1 -or $t.Actions[0].Execute -notmatch '\\\\wscript\.exe$' -or $t.Actions[0].Arguments -notmatch 'QuestLogWorkerRuntime'){throw 'Legacy action changed'}; "
  ps+="if(@(Get-CimInstance Win32_Process | Where-Object { ($_.CommandLine -match 'bootstrap_questlog_workers\.py' -and $_.CommandLine -match '--pump\s+addon') -or $_.CommandLine -match 'foreground_once\.py' }).Count -gt 0){throw 'Legacy controller process present; retained'}; "
  ps+="$backup='"+str(backup).replace("'","''")+"'; if(!(Test-Path -LiteralPath $backup)){Export-ScheduledTask -TaskName $name -TaskPath '\\' | Set-Content -LiteralPath $backup -Encoding Unicode}; if($t.Settings.Enabled){Disable-ScheduledTask -TaskName $name -TaskPath '\\' | Out-Null}; if((Get-ScheduledTask -TaskName $name).Settings.Enabled){throw 'Legacy task still enabled'}"
  ps+="; if((Get-ScheduledTask -TaskName $name).State -eq 'Running' -or @(Get-CimInstance Win32_Process | Where-Object { ($_.CommandLine -match 'bootstrap_questlog_workers\.py' -and $_.CommandLine -match '--pump\s+addon') -or $_.CommandLine -match 'foreground_once\.py' }).Count -gt 0){throw 'Legacy controller appeared during transition; candidate12 not started'}"
  r=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',ps],capture_output=True,text=True,timeout=45)
  if r.returncode:
   detail=(r.stderr or r.stdout)[:2400]
   if re.search(r'(?i)bearer|password|secret|token|private.key|sk-[a-z0-9]|gh[pousr]_',detail):detail='withheld_possible_sensitive_error'
   report['ffxiv_scheduler_error']={'exit_code':r.returncode,'message':detail}
   raise RuntimeError('Legacy FFXIV not retired; exact scheduler diagnostic attached; no forced stop')
  helper=Path(__file__).with_name('activate_windows_candidate12.py')
  assert hashlib.sha256(helper.read_bytes()).hexdigest()=='9cd1e821210382b46f723227467d99bdd1cef926fe97261cfd0e64e1a2cfa398'
  import importlib.util
  spec=importlib.util.spec_from_file_location('approved_bootstrap',helper);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
  child=module.CHILD.replace(" -or $_.TaskName -match 'QuestLog.*(Addon|FFXIV)'"," -or ($_.TaskName -match 'QuestLog.*(Addon|FFXIV)' -and $_.Settings.Enabled)")
  worker,pin,proof,binding=module.ROLES['ffxiv']
  r=subprocess.run([PYTHON,'-I','-B','-c',child,str(base/'ffxiv/runtime'),str(base/'ffxiv/config/config.json'),pin,proof,binding,worker],capture_output=True,text=True,timeout=180)
  if r.returncode:
   detail=(r.stderr or r.stdout)[:2400]
   if re.search(r'(?i)bearer|password|secret|token|private.key|sk-[a-z0-9]|gh[pousr]_',detail):detail='withheld_possible_sensitive_error'
   report['ffxiv_launcher_error']={'exit_code':r.returncode,'message':detail}
   raise RuntimeError('FFXIV candidate12 startup stopped; legacy definition and journals retained')
  report['roles']['ffxiv']=json.loads(r.stdout.strip().splitlines()[-1])
 except Exception as e:report['roles']['ffxiv']={'state':'blocked','reason':str(e) if isinstance(e,RuntimeError) else type(e).__name__}
 if args.ffxiv_only:report['roles']['desktop']={'state':'not_changed'}
 else:
  r=subprocess.run([PYTHON,'-I','-B','-c',DESKTOP,str(base)],capture_output=True,text=True,timeout=180)
  if r.returncode:report['roles']['desktop']={'state':'blocked','reason':'Desktop native proof failed; no registration or install performed'}
  else:report['roles']['desktop']=json.loads(r.stdout.strip().splitlines()[-1])
 name='WINDOWS-REMAINING-WORKERS-'+uuid.uuid4().hex+'.zip';path=out/name
 with zipfile.ZipFile(path,'x',zipfile.ZIP_DEFLATED) as z:
  z.writestr('report.json',json.dumps(report,sort_keys=True,indent=2))
  if report['roles']['desktop'].get('state')=='desktop_native_prepared_not_registered':
   for filename in ('registration.json','proof.json'):z.write(base/'desktop/config'/filename,'desktop/'+filename)
 subprocess.run(['scp','-F',r'C:\Users\Tom\.ssh\config',str(path),'chcmty:/home/fulldata/ServerHandoffs/inbox/'+name],check=True,timeout=60)
 pin=hashlib.sha256(path.read_bytes()).hexdigest()
 remote=subprocess.run(['ssh','-F',r'C:\Users\Tom\.ssh\config','chcmty','sha256sum -- /home/fulldata/ServerHandoffs/inbox/'+name],capture_output=True,text=True,check=True,timeout=30)
 if remote.stdout.split()[0]!=pin:raise RuntimeError('Report delivery mismatch')
 print(json.dumps({'status':'remaining_workers_report_delivered','artifact':name,'sha256':pin,**report}))
if __name__=='__main__':main()
