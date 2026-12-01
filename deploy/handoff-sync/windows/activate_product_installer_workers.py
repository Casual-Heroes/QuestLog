"""Activate only three proven installer worker profiles; never change apps."""
import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid

from activate_worker_runtime_update import VERIFY,idle,powershell,quote,sha,validate_old_action
from prepare_worker_runtime_update import scheduled_task_command,task_config
from collect_native_worker_status import DESTINATIONS,send


def validate_candidate(spec,old,new):
    if any(old['profile'][k]!=new['profile'][k] for k in (
        'worker_id','device_id','chat_id','repository','worktree','lock_id','public_key','team')):
        raise RuntimeError('worker_identity_changed')
    if (new['profile']['worker_id']!=spec['worker_id'] or new['profile']['recipes']!=spec['recipes']
        or set(new['profile']['allowed_actions'])!=set(old['profile']['allowed_actions'])|{'install','rollback'}
        or {'restart','activate'} & set(new['profile']['allowed_actions'])):
        raise RuntimeError('only_pinned_installer_actions_allowed')
    for key in ('source_roots','signer','private_roots'):
        if new[key]!=old[key]:raise RuntimeError('existing_private_or_source_boundary_changed')
    proof=Path(new['sandbox_proof'])
    if sha(proof)!=spec['proof_sha256']:raise RuntimeError('native_proof_changed')
    registration=Path(spec['config_path']).parent/'registration.proposed.json'
    if sha(registration)!=spec['registration_sha256']:raise RuntimeError('proposed_registration_changed')
    if new['profile']!=json.loads(registration.read_text()):raise RuntimeError('profile_registration_mismatch')
    launcher=Path(new['windowless_python'])
    if sha(launcher)!=new['windowless_python_sha256']:raise RuntimeError('launcher_bytes_changed')


def transition(plan,staged,remote,marker,plan_pin):
    progress={'schema':'questlog.windows-installer.activation.v1','phase':'preflight_verified',
        'plan_sha256':plan_pin,'roles':{},'product_changes':False,'tasks_created':False,'tasks_approved':False}
    def save():marker.write_text(json.dumps(progress,indent=2)+'\n',encoding='utf-8')
    # Suspend claims under the central lock BEFORE stopping any native process.
    # If any phase fails, preserve all state and require reconciliation.
    save();remote('suspend');progress['phase']='claims_suspended';save()
    for role,(action,old,new) in staged.items():
        spec=plan['roles'][role];name='QuestLog Native Executor '+spec['worker_id']
        backup=Path(new['state_dir'])/'startup-before-product-install01.json'
        with backup.open('x') as stream:stream.write(json.dumps(action,indent=2)+'\n')
        idle(old)
        powershell('Stop-ScheduledTask -TaskPath '+quote(action['TaskPath'])+' -TaskName '+quote(name))
        idle(old);idle(new)
        progress['roles'][role]={'state':'old_worker_stopped','backup':str(backup)};save()
    remote('promote');progress['phase']='registrations_promoted';save()
    for role,(action,old,new) in staged.items():
        spec=plan['roles'][role];name='QuestLog Native Executor '+spec['worker_id']
        entry=Path(new['runtime_dir'])/'scripts/supervise_questlog_executor.py'
        arguments='-I -B "'+str(entry)+'" --config "'+spec['config_path']+'" --sha256 '+spec['config_sha256']
        code='$a=New-ScheduledTaskAction -Execute '+quote(new['windowless_python'])+' -Argument '+quote(arguments)+' -WorkingDirectory '+quote(entry.parent)+'; '
        code+='Set-ScheduledTask -TaskPath '+quote(action['TaskPath'])+' -TaskName '+quote(name)+' -Action $a | Out-Null; '
        code+='Start-ScheduledTask -TaskPath '+quote(action['TaskPath'])+' -TaskName '+quote(name)
        powershell(code)
        observed=json.loads(powershell(scheduled_task_command(spec['worker_id'])))
        validate_old_action(observed,new,Path(spec['config_path']),spec['config_sha256'])
        progress['roles'][role]['state']='installer_worker_started_acceptance_pending';save()
    progress['phase']='installer_workers_started_acceptance_pending';save()
    return progress


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply',required=True,action='store_true')
    parser.add_argument('--plan-sha256',required=True);args=parser.parse_args()
    if (sys.platform!='win32' or not sys.stdin.isatty() or
        os.environ.get('USERNAME','').lower()!='tom' or ctypes.windll.shell32.IsUserAnAdmin()):
        raise RuntimeError('normal_tom_owner_terminal_required')
    if Path(os.environ['LOCALAPPDATA'])!=Path(r'C:\Users\Tom\AppData\Local'):
        raise RuntimeError('registered_windows_user_required')
    home=Path(__file__).parent;planfile=home/'windows-installer-activation-plan01.json'
    if sha(planfile)!=args.plan_sha256:raise RuntimeError('exact_windows_installer_plan_required')
    plan=json.loads(planfile.read_text())
    if set(plan['roles'])!={'desktop','ffxiv','wow'}:raise RuntimeError('exact_three_roles_required')
    for name,pin in plan['windows_files'].items():
        if sha(home/name)!=pin:raise RuntimeError('activation_package_changed')
    base=Path(os.environ['LOCALAPPDATA'])/'QuestLogNativePreparation/20261121-product-install03'
    marker=base/'installer-activation01.json'
    if marker.exists():raise RuntimeError('existing_activation_preserved_do_not_replay')
    staged={}
    for role,spec in plan['roles'].items():
        action=json.loads(powershell(scheduled_task_command(spec['worker_id'])))
        oldpath,_,old=task_config(action,spec['worker_id'],{spec['old_config_sha256']})
        if action['TaskPath']!=spec['scheduled_task_path']:raise RuntimeError('task_folder_changed')
        validate_old_action(action,old,oldpath,spec['old_config_sha256'],spec)
        newpath=Path(spec['config_path'])
        if sha(newpath)!=spec['config_sha256']:raise RuntimeError('new_configuration_changed')
        new=json.loads(newpath.read_text());validate_candidate(spec,old,new)
        if (Path(new['state_dir'])/'startup-before-product-install01.json').exists():
            raise RuntimeError('existing_startup_backup_preserved')
        idle(old);idle(new)
        subprocess.run([str(Path(new['windowless_python']).with_name('python.exe')),'-I','-B',
            '-c',VERIFY,str(newpath),spec['config_sha256']],check=True,timeout=90)
        staged[role]=(action,old,new)
    sshconfig=Path(os.environ['USERPROFILE'])/'.ssh/config'
    ssh=['ssh','-F',str(sshconfig),'-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','ConnectTimeout=8']
    def remote(phase):
        command=('cd /srv/ch-webserver && chwebsiteprj/bin/python -B '
            'scripts/owner_windows_product_installers.py --plan-sha256 '+args.plan_sha256+' --phase '+phase)
        subprocess.run([*ssh,*(['-tt'] if phase!='check' else []),'chcmty',command],
            check=True,timeout=300 if phase!='check' else 90)
    remote('check')
    progress=transition(plan,staged,remote,marker,args.plan_sha256)
    report=base/('WINDOWS-INSTALLER-ACTIVATION-20261121-'+uuid.uuid4().hex+'.json')
    report.write_text(json.dumps(progress,indent=2)+'\n')
    deliveries={team:send(report,sshconfig,host,dest) for team,(host,dest) in DESTINATIONS.items()}
    print(json.dumps({**progress,'deliveries':deliveries}))


if __name__=='__main__':main()
