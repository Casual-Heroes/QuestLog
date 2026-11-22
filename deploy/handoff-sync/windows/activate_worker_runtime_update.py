"""Owner-only matched startup of the three prepared Windows workers, no apps."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import sqlite3
import subprocess
import sys
import ctypes

def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def quote(value):return "'"+str(value).replace("'","''")+"'"
def powershell(code):
    return subprocess.check_output(['powershell.exe','-NoProfile','-NonInteractive','-Command',
        "$ErrorActionPreference='Stop'; "+code],text=True,stderr=subprocess.DEVNULL,timeout=30)

def idle(c):
    p=Path(c['state_dir'])/'execution.sqlite3'
    if p.exists():
        with sqlite3.connect(p.resolve().as_uri()+'?mode=ro',uri=True) as db:
            row=db.execute("SELECT v FROM state WHERE k='active'").fetchone()
            if row and json.loads(row[0]) is not None:raise RuntimeError('active_or_uncertain_journal_preserved')

def validate_old_action(action,config,path,pin,observed=None):
    # The owner plan may bind an independently observed existing action whose
    # launcher differs from the old config (FFXIV's prior Python repair).
    # This is an exact executable/bytes/arguments pin, never a launcher allowlist.
    expected=observed['old_scheduled_executable'] if observed else config['windowless_python']
    if os.path.normcase(action['Execute'])!=os.path.normcase(expected):
        raise RuntimeError('scheduled_launcher_changed')
    if observed:
        if sha(Path(action['Execute']))!=observed['old_scheduled_executable_sha256']:
            raise RuntimeError('scheduled_launcher_bytes_changed')
        if hashlib.sha256(action['Arguments'].encode()).hexdigest()!=observed['old_scheduled_arguments_sha256']:
            raise RuntimeError('scheduled_arguments_bytes_changed')
    parts=[part[1:-1] if part.startswith('"') and part.endswith('"') else part
        for part in shlex.split(action['Arguments'],posix=False)]
    expected=['-I','-B',str(Path(config['runtime_dir'])/'scripts/supervise_questlog_executor.py'),
        '--config',str(path),'--sha256',pin]
    if [os.path.normcase(v) for v in parts]!=[os.path.normcase(v) for v in expected]:
        raise RuntimeError('scheduled_arguments_changed_or_unexpected')

VERIFY=r'''
import json,sys,hashlib
from pathlib import Path
p=Path(sys.argv[1]);pin=sys.argv[2]
assert hashlib.sha256(p.read_bytes()).hexdigest()==pin
c=json.loads(p.read_text());sys.path.insert(0,c['runtime_dir'])
from questlog_executor.policy import check_config,permissions
from questlog_executor.rpc import RPC
check_config(c,p)
r=RPC(c['codex_binary'],c['codex_sha256'],permissions(c,c['source_roots'],False))
try:
 v=r.call('thread/resume',{'threadId':c['profile']['chat_id'],'cwd':c['profile']['worktree'],
  'approvalPolicy':'never','permissions':r.profile,'excludeTurns':True})
 assert v['thread']['id']==c['profile']['chat_id'] and v['cwd']==c['profile']['worktree']
 assert v['approvalPolicy']=='never' and v['activePermissionProfile']['id']==r.profile
 assert r.call('thread/read',{'threadId':c['profile']['chat_id'],'includeTurns':False})['thread']['status']['type']=='idle'
finally:r.close()
print(json.dumps({'worker_id':c['profile']['worker_id'],'thread_resume_verified':True,'model_turn_started':False}))
'''

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--apply',required=True,action='store_true');p.add_argument('--plan-sha256',required=True);a=p.parse_args()
    if sys.platform!='win32' or not sys.stdin.isatty() or ctypes.windll.shell32.IsUserAnAdmin():
        raise RuntimeError('normal_owner_windows_terminal_required')
    if Path(os.environ['LOCALAPPDATA'])!=Path(r'C:\Users\Tom\AppData\Local'):raise RuntimeError('registered_windows_user_required')
    home=Path(__file__).parent;planfile=home/'windows-plan.json'
    if sha(planfile)!=a.plan_sha256:raise RuntimeError('exact_owner_activation_plan_required')
    plan=json.loads(planfile.read_text())
    if plan.get('preparation_directory')!='20261121-findings02':raise RuntimeError('matched_findings_runtime_plan_required')
    base=Path(os.environ['LOCALAPPDATA'])/'QuestLogNativePreparation/20261121-findings02'
    marker=base/'activation-state.json'
    if marker.exists():raise RuntimeError('existing_activation_preserved_do_not_blindly_replay')
    from prepare_worker_runtime_update import scheduled_task_command,task_config
    staged={}
    for role,spec in plan['roles'].items():
        action=json.loads(powershell(scheduled_task_command(spec['worker_id'])))
        oldpath,_,old=task_config(action,spec['worker_id'],{spec['old_config_sha256']})
        if action['TaskPath']!=spec['scheduled_task_path']:raise RuntimeError('task_folder_changed')
        validate_old_action(action,old,oldpath,spec['old_config_sha256'],spec)
        newpath=Path(spec['config_path'])
        if sha(newpath)!=spec['config_sha256']:raise RuntimeError('new_configuration_changed')
        new=json.loads(newpath.read_text());proof=Path(new['sandbox_proof'])
        if sha(proof)!=spec['proof_sha256']:raise RuntimeError('native_proof_changed')
        if new['profile']['worker_id']!=spec['worker_id']:raise RuntimeError('new_worker_identity_changed')
        launcher=Path(new['windowless_python'])
        if sha(launcher)!=new['windowless_python_sha256']:raise RuntimeError('windowless_launcher_hash_changed')
        idle(old);idle(new)
        native_python=launcher.with_name('python.exe')
        subprocess.run([str(native_python),'-I','-B','-c',VERIFY,str(newpath),spec['config_sha256']],check=True,timeout=60)
        staged[role]=(action,old,new)
    sshconfig=Path(os.environ['USERPROFILE'])/'.ssh/config'
    ssh=['ssh','-F',str(sshconfig),'-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','ConnectTimeout=8']
    remote='cd /srv/ch-webserver && chwebsiteprj/bin/python -B runtime_data/reviews/20261121-worker-automation01/owner_promote_windows.py '
    remote+='--plan-sha256 '+a.plan_sha256
    subprocess.run([*ssh,'chcmty',remote+' --check'],check=True,timeout=45)
    progress={'schema':'questlog.windows-worker-activation.v1','plan_sha256':a.plan_sha256,'phase':'preflight_verified','roles':{}}
    def save():marker.write_text(json.dumps(progress,indent=2)+'\n',encoding='utf-8')
    save()
    for role,(action,old,new) in staged.items():
        name='QuestLog Native Executor '+plan['roles'][role]['worker_id'];taskpath=action['TaskPath']
        backup=Path(new['state_dir'])/'startup-before-automation01.json'
        if backup.exists():raise RuntimeError('existing_startup_backup_preserved')
        backup.write_text(json.dumps({k:action[k] for k in ['TaskName','TaskPath','Execute','Arguments']},indent=2)+'\n')
        powershell('Stop-ScheduledTask -TaskPath '+quote(taskpath)+' -TaskName '+quote(name))
        idle(old);progress['roles'][role]={'state':'old_worker_stopped','backup':str(backup)};save()
    # This fixed owner procedure prompts for Server A sudo inside the terminal.
    # No password is captured by this script. No model or web request can invoke it.
    subprocess.run([*ssh,'-tt','chcmty',remote+' --apply'],check=True)
    progress['phase']='registrations_promoted';save()
    for role,(action,old,new) in staged.items():
        spec=plan['roles'][role];name='QuestLog Native Executor '+spec['worker_id']
        entry=Path(new['runtime_dir'])/'scripts/supervise_questlog_executor.py'
        arguments='-I -B "'+str(entry)+'" --config "'+spec['config_path']+'" --sha256 '+spec['config_sha256']
        code='$a=New-ScheduledTaskAction -Execute '+quote(new['windowless_python'])+' -Argument '+quote(arguments)+' -WorkingDirectory '+quote(entry.parent)+'; '
        code+='Set-ScheduledTask -TaskPath '+quote(action['TaskPath'])+' -TaskName '+quote(name)+' -Action $a | Out-Null; '
        code+='Start-ScheduledTask -TaskPath '+quote(action['TaskPath'])+' -TaskName '+quote(name)
        powershell(code)
        progress['roles'][role]['state']='worker_started_acceptance_pending';save()
    progress['phase']='workers_started_acceptance_pending';save()
    from collect_native_worker_status import send,DESTINATIONS
    import uuid
    report=base/('WINDOWS-WORKER-ACTIVATION-20261121-'+uuid.uuid4().hex+'.json');report.write_text(json.dumps(progress,indent=2)+'\n')
    deliveries={team:send(report,sshconfig,host,destination) for team,(host,destination) in DESTINATIONS.items()}
    print(json.dumps({'status':progress['phase'],'roles':progress['roles'],'deliveries':deliveries,'product_changes':False}))

if __name__=='__main__':main()
