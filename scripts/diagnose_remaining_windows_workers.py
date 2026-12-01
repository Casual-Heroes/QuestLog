"""Inspect FFXIV guards and retry Desktop preparation with bounded diagnostics.

No scheduled-task mutation, registration, launcher installation or model turn.
"""
import hashlib,json,os,sqlite3,subprocess,uuid,zipfile
from pathlib import Path
import finish_windows_worker_bootstrap as bootstrap

PS=r'''
$ErrorActionPreference='Stop'
try {
 $t=Get-ScheduledTask -TaskName 'QuestLog Addon Worker' -TaskPath '\'
 $a=@($t.Actions)
 $procs=@(Get-CimInstance Win32_Process | Where-Object {
  ($_.CommandLine -match 'bootstrap_questlog_workers\.py' -and $_.CommandLine -match '--pump\s+addon') -or
  $_.CommandLine -match 'foreground_once\.py'
 })
 [pscustomobject]@{state=[string]$t.State;enabled=[bool]$t.Settings.Enabled;
  run_level=[string]$t.Principal.RunLevel;logon_type=[string]$t.Principal.LogonType;
  action_count=$a.Count;wscript_matches=($a.Count -eq 1 -and $a[0].Execute -match '\\wscript\.exe$');
  runtime_argument_matches=($a.Count -eq 1 -and $a[0].Arguments -match 'QuestLogWorkerRuntime');
  legacy_processes=@($procs | ForEach-Object { [pscustomobject]@{pid=$_.ProcessId;name=$_.Name} })
 } | ConvertTo-Json -Depth 4 -Compress
} catch {
 [pscustomobject]@{state='inspection_failed';category=[string]$_.CategoryInfo.Category;
  exception_type=$_.Exception.GetType().Name;hresult=$_.Exception.HResult} | ConvertTo-Json -Compress
}
'''

def main():
 if os.name!='nt':raise RuntimeError('Windows required')
 import ctypes
 if ctypes.windll.shell32.IsUserAnAdmin():raise RuntimeError('Normal non-Administrator PowerShell required')
 base=Path(os.environ['LOCALAPPDATA'])/'QuestLogNativePreparation/20261117-candidate12'
 out=base/'outbox';out.mkdir(parents=True,exist_ok=True)
 report={'schema':'questlog.windows-bootstrap.diagnostics.v1','scheduled_tasks_changed':False}
 result=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',PS],capture_output=True,text=True,timeout=45)
 try:report['ffxiv']=json.loads(result.stdout)
 except ValueError:report['ffxiv']={'state':'inspection_failed','exit_code':result.returncode}
 legacy=Path(os.environ['LOCALAPPDATA'])/'Alfador/AddonDispatcherDevelopment/operations.sqlite'
 if legacy.exists():
  try:
   with sqlite3.connect(legacy.as_uri()+'?mode=ro',uri=True) as db:
    row=db.execute("SELECT value FROM values_table WHERE key='active'").fetchone()
    report['legacy_journal_active']=bool(row and json.loads(row[0]) is not None)
  except Exception as error:report['legacy_journal_error']=type(error).__name__
 registration=Path(os.environ['LOCALAPPDATA'])/'QuestLogDesktopWorker/registration.json'
 report['desktop_registration_exists']=registration.is_file()
 if registration.is_file():
  raw=registration.read_bytes();report['desktop_registration_utf8_bom']=raw.startswith(b'\xef\xbb\xbf')
  try:
   profile=json.loads(raw.decode('utf-8-sig'))
   report['desktop_registration_fields']=[name for name in ('worker_id','public_key','chat_id','worktree','repository','device_id','lock_id','team') if name in profile]
  except Exception as error:report['desktop_registration_error']=type(error).__name__
 # BOM-aware JSON reading changes no identity/configuration or authority.
 child=bootstrap.DESKTOP.replace("regular(private/'registration.json').read_text()", "regular(private/'registration.json').read_text(encoding='utf-8-sig')")
 wrapper='import json,sys,traceback,re\ntry:\n'+''.join(' '+line+'\n' for line in child.splitlines())+'''
except Exception as error:
 tb=traceback.extract_tb(error.__traceback__)
 detail={'state':'blocked','exception_type':type(error).__name__,'frames':[{'file':Path(f.filename).name,'line':f.lineno,'function':f.name} for f in tb[-5:]]}
 if isinstance(error,KeyError):detail['missing_field']=str(error.args[0])[:80]
 if type(error).__name__ in ('Halt','RPCRejected') and re.fullmatch('[a-z0-9_,.-]{1,180}',str(error)):detail['reason']=str(error)
 if isinstance(error,OSError):detail.update(errno=error.errno,winerror=getattr(error,'winerror',None))
 if hasattr(error,'code'):detail['rpc_code']=error.code
 if hasattr(error,'detail'):
  message=error.detail[:1800]
  if re.search(r'(?i)bearer|password|secret|token|private.key|sk-[a-z0-9]|gh[pousr]_',message):message='withheld_possible_sensitive_error'
  detail['rpc_message']=message
  detail['rpc_categories']=[name for name,text in {'root_read_required':'requires effective `:root` read access','permission_denied':'Permission denied','access_denied':'Access is denied','synthetic_negative_exit':'sandbox denied exec error, exit code: 1'}.items() if text in error.detail]
 print(json.dumps(detail));sys.exit(1)
'''
 result=subprocess.run([bootstrap.PYTHON,'-I','-B','-c',wrapper,str(base)],capture_output=True,text=True,timeout=180)
 try:report['desktop']=json.loads(result.stdout.strip().splitlines()[-1])
 except (ValueError,IndexError):report['desktop']={'state':'child_failed_before_diagnostic','exit_code':result.returncode}
 name='WINDOWS-REMAINING-DIAGNOSTIC-'+uuid.uuid4().hex+'.zip';path=out/name
 with zipfile.ZipFile(path,'x',zipfile.ZIP_DEFLATED) as archive:
  archive.writestr('report.json',json.dumps(report,sort_keys=True,indent=2))
  if report['desktop'].get('state')=='desktop_native_prepared_not_registered':
   for filename in ('registration.json','proof.json'):archive.write(base/'desktop/config'/filename,'desktop/'+filename)
 subprocess.run(['scp','-F',str(Path.home()/'.ssh/config'),str(path),'chcmty:/home/fulldata/ServerHandoffs/inbox/'+name],check=True,timeout=60)
 pin=hashlib.sha256(path.read_bytes()).hexdigest()
 remote=subprocess.run(['ssh','-F',str(Path.home()/'.ssh/config'),'chcmty','sha256sum -- /home/fulldata/ServerHandoffs/inbox/'+name],capture_output=True,text=True,check=True,timeout=30)
 if remote.stdout.split()[0]!=pin:raise RuntimeError('Diagnostic delivery checksum mismatch')
 print(json.dumps({'status':'remaining_worker_diagnostic_delivered','artifact':name,'sha256':pin,**report}))

if __name__=='__main__':main()
