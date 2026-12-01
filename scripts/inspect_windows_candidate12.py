"""Read only worker launcher/journal/input metadata; return public diagnostics."""
import hashlib,json,os,sqlite3,subprocess,uuid
from pathlib import Path
def main():
 if os.name!='nt':raise RuntimeError('Windows required')
 base=Path(os.environ['LOCALAPPDATA'])/'QuestLogNativePreparation/20261117-candidate12'
 report={'schema':'questlog.windows-worker.reconciliation.v1','roles':{},'tasks_changed':False}
 command="$ErrorActionPreference='Stop'; @(Get-ScheduledTask | Where-Object { $_.TaskName -match 'QuestLog.*(Addon|FFXIV|WoW|eae780be|520cc8a3)' } | ForEach-Object { $t=$_; $i=Get-ScheduledTaskInfo -TaskName $t.TaskName -TaskPath $t.TaskPath; [pscustomobject]@{name=$t.TaskName; path=$t.TaskPath; state=[string]$t.State; enabled=$t.Settings.Enabled; last_result=$i.LastTaskResult; executables=@($t.Actions | ForEach-Object { $_.Execute }); candidate12=(@($t.Actions | Where-Object { $_.Arguments -like '*20261117-candidate12*' }).Count -gt 0)} }) | ConvertTo-Json -Depth 5 -Compress"
 r=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',command],capture_output=True,text=True,check=True,timeout=30)
 report['scheduled_tasks']=json.loads(r.stdout) if r.stdout.strip() else []
 for role in ('ffxiv','wow'):
  path=base/role/'config/config.json';c=json.loads(path.read_text())
  data={'worker_id':c['profile']['worker_id'],'config_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
   'artifacts':c['artifacts'],'review_checks':c['required_checks']['review'],'journals':[]}
  for candidate in ('20261116-candidate11','20261117-candidate12'):
   state=Path(os.environ['LOCALAPPDATA'])/'QuestLogNativePreparation'/candidate/role/'state'
   journal=state/'execution.sqlite3'
   item={'candidate':candidate,'journal_exists':journal.exists(),'active':False}
   if journal.exists():
    with sqlite3.connect(journal.as_uri()+'?mode=ro',uri=True) as db:
     row=db.execute("SELECT v FROM state WHERE k='active'").fetchone();active=json.loads(row[0]) if row else None
     item['active']=bool(active)
     if active:item.update(phase=active.get('phase'),task_id=active.get('task',{}).get('id'))
   status=state/'supervisor-status.json'
   if status.exists():item['supervisor']=json.loads(status.read_text())
   data['journals'].append(item)
  report['roles'][role]=data
 out=base/'outbox';out.mkdir(parents=True,exist_ok=True)
 name='WINDOWS-CANDIDATE12-RECONCILIATION-'+uuid.uuid4().hex+'.json';p=out/name
 with p.open('xb') as f:f.write((json.dumps(report,sort_keys=True,indent=2)+'\n').encode())
 subprocess.run(['scp','-F',r'C:\Users\Tom\.ssh\config',str(p),'chcmty:/home/fulldata/ServerHandoffs/inbox/'+name],check=True,timeout=60)
 pin=hashlib.sha256(p.read_bytes()).hexdigest()
 remote=subprocess.run(['ssh','-F',r'C:\Users\Tom\.ssh\config','chcmty','sha256sum -- /home/fulldata/ServerHandoffs/inbox/'+name],capture_output=True,text=True,check=True,timeout=30)
 if remote.stdout.split()[0]!=pin:raise RuntimeError('Report delivery mismatch')
 print(json.dumps({'status':'reconciliation_delivered','artifact':name,'sha256':pin,'tasks':report['scheduled_tasks'],'roles':report['roles']}))
if __name__=='__main__':main()
