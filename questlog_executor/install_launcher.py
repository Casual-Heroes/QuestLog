"""Explicit current-user worker installation; never install/restart a product."""
import argparse,json,os,subprocess,sys
from pathlib import Path
from .state import Halt,regular,file_sha,canonical
from .policy import check_config

def windows_script(python,entry,config,pin,name):
    entry=Path(entry)
    def q(value):return "'"+str(value).replace("'","''")+"'"
    arguments='-I -B "'+str(entry)+'" --config "'+str(config)+'" --sha256 '+pin
    return '\n'.join([
        "$ErrorActionPreference='Stop'",'$name='+q(name),
        '$action=New-ScheduledTaskAction -Execute '+q(python)+' -Argument '+q(arguments)+' -WorkingDirectory '+q(entry.parent),
        '$who=[Security.Principal.WindowsIdentity]::GetCurrent().Name',
        '$principal=New-ScheduledTaskPrincipal -UserId $who -LogonType Interactive -RunLevel Limited',
        '$trigger=New-ScheduledTaskTrigger -AtLogOn -User $who',
        '$settings=New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -StartWhenAvailable',
        "if(Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue){throw 'Existing executor task preserved; review its configuration before replacing it.'}",
        'Register-ScheduledTask -TaskName $name -Action $action -Principal $principal -Trigger $trigger -Settings $settings | Out-Null',
        'Start-ScheduledTask -TaskName $name',
        '[pscustomobject]@{status="native_worker_task_installed"; task=$name; product_install=$false; production_restart=$false} | ConvertTo-Json -Compress'])

def main():
    p=argparse.ArgumentParser();p.add_argument('--config',type=Path,required=True);p.add_argument('--sha256',required=True)
    p.add_argument('--install',required=True,action='store_true');p.add_argument('--confirm-registration-and-old-worker-stopped',required=True,action='store_true')
    a=p.parse_args()
    if file_sha(regular(a.config))!=a.sha256:raise Halt('approved_configuration_changed')
    config=json.loads(a.config.read_text());check_config(config,a.config)
    proof=json.loads(regular(config['sandbox_proof']).read_text())
    if proof.get('configuration_sha256')!=a.sha256 or proof.get('status')!='passed':raise Halt('native_preflight_required')
    if os.name=='nt' and proof.get('command_cancellation_verified') is not True:
        raise Halt('windows_command_cancellation_proof_required')
    role=config['profile']['worker_id'];entry=regular(Path(config['runtime_dir'])/'scripts/supervise_questlog_executor.py')
    receipt=Path(config['state_dir'])/'launcher-installation.json'
    if receipt.exists():raise Halt('previous_launcher_receipt_preserved')
    if os.name=='nt':
        launcher=regular(config['windowless_python'])
        if file_sha(launcher)!=config['windowless_python_sha256']:raise Halt('windowless_python_pin_changed')
        name='QuestLog Native Executor '+role
        script=Path(config['state_dir'])/'install-launcher.ps1'
        script.write_text(windows_script(launcher,entry,a.config,a.sha256,name),encoding='utf-8')
        result=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-File',str(script)],capture_output=True,timeout=60)
        if result.returncode:raise Halt('scheduler_install_failed_review_local_task_state_no_blind_retry')
        unit=name
    else:
        unit='questlog-native-executor-'+role+'.service'
        directory=Path.home()/'.config/systemd/user';directory.mkdir(parents=True,exist_ok=True);path=directory/unit
        if path.exists():raise Halt('existing_executor_service_preserved')
        def quote(value):return '"'+str(value).replace('\\','\\\\').replace('"','\\"').replace('%','%%')+'"'
        command=' '.join(map(quote,[sys.executable,'-I','-B',entry,'--config',a.config,'--sha256',a.sha256]))
        path.write_text('[Unit]\nDescription=QuestLog approved native worker\nAfter=network-online.target\n\n[Service]\nType=simple\nExecStart='+command+
            '\nRestart=no\nUMask=0077\n\n[Install]\nWantedBy=default.target\n')
        subprocess.run(['systemctl','--user','daemon-reload'],check=True,timeout=30)
        subprocess.run(['systemctl','--user','enable','--now',unit],check=True,timeout=30)
    value={'schema':'questlog.executor.launcher-installation.v1','status':'launcher_installed_acceptance_pending',
        'worker_id':role,'configuration_sha256':a.sha256,'launcher':unit,'product_installed':False,'production_services_restarted':False}
    receipt.write_bytes(canonical(value));print(json.dumps(value))

if __name__=='__main__':main()
