"""Prepare three existing Windows worker runtimes; never register or start them."""
import ctypes
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import uuid
import zipfile

RUNTIME_SHA256='311cacb6ccde4f3e3e2f52a0c364e4aa32600a9e641e02cb2de1aed051ea42f1'
ROLES={'desktop':('dc35a511-4fd2-44a8-bc44-982e1ac947ff',{
    '2cdc6c34c7833325d22f98a609251e245b183f88393bd7c8005fbe1d91776da3',
    'efe8d096ef8957b3747097c4159a45e335d66110e7986a357f93bada5c1dad42',
    'be862490d6c681afff9d139f277871df09c4a09a4fa64c6c65c342af77554c8a'}),
    'ffxiv':('eae780be-d69d-49b8-91da-9d23d1a33e28',{'3998c1b4a6ecf3be348a17216583037811eab1068d97938dffbce2c047813ade'}),
    'wow':('520cc8a3-2977-42c7-a9fe-0b65c044bc9d',{'8008470a84c3ae2044b941f9ec8ef281cf65a7c0aa5714e840a41e20fd8e381f'})}

def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()

def scheduled_task_command(worker):
    return (r"$ErrorActionPreference='Stop'; $t=Get-ScheduledTask -TaskPath '\' -TaskName 'QuestLog Native Executor "+worker+
        "'; if(@($t.Actions).Count -ne 1){throw 'one_action_required'}; $t.Actions[0] | Select-Object Execute,Arguments | ConvertTo-Json -Compress")

def task_config(action,worker,allowed):
    """Only the named task's hash-bound configuration is a preparation input."""
    arguments=action['Arguments']
    if len(re.findall(r'(?:^|\s)--config\s+',arguments))!=1 or len(re.findall(r'(?:^|\s)--sha256\s+',arguments))!=1:
        raise RuntimeError('one_scheduled_configuration_required')
    path=re.search(r'(?:^|\s)--config\s+(?:"([^"]+)"|(\S+))(?=\s|$)',arguments)
    pin=re.search(r'(?:^|\s)--sha256\s+([a-f0-9]{64})(?=\s|$)',arguments)
    if not path or not pin or pin[1] not in allowed:raise RuntimeError('scheduled_configuration_not_in_reviewed_set')
    original=Path(path[1] or path[2])
    if not original.is_absolute() or original.is_symlink() or any(p.is_symlink() for p in original.parents):
        raise RuntimeError('regular_absolute_configuration_required')
    if sha(original)!=pin[1]:raise RuntimeError('scheduled_configuration_hash_changed')
    value=json.loads(original.read_text(encoding='utf-8-sig'))
    if value['profile']['worker_id']!=worker:raise RuntimeError('scheduled_worker_identity_changed')
    return original,pin[1],value

def stage(archive,runtime):
    if runtime.exists():raise RuntimeError('prepared_runtime_exists_preserve_before_retry')
    with zipfile.ZipFile(archive) as z:
        names=z.namelist()
        if len(names)!=len(set(names)):raise RuntimeError('duplicate_archive_members')
        pins=dict((line.split('  ',1)[1],line.split('  ',1)[0]) for line in z.read('MANIFEST.sha256').decode().splitlines())
        if set(pins)!=set(names)-{'MANIFEST.sha256'}:raise RuntimeError('complete_runtime_manifest_required')
        for name,pin in pins.items():
            if hashlib.sha256(z.read(name)).hexdigest()!=pin:raise RuntimeError('runtime_member_changed')
        for name in names:
            if name.startswith('/') or '..' in name.split('/') or '\\' in name or ':' in name:
                raise RuntimeError('unsafe_runtime_member')
            if not name.startswith('native-runtime/'):continue
            target=runtime/name.removeprefix('native-runtime/')
            target.parent.mkdir(parents=True,exist_ok=True)
            with target.open('xb') as f:f.write(z.read(name))

def main():
    if sys.platform!='win32' or Path(os.environ.get('LOCALAPPDATA',''))!=Path(r'C:\Users\Tom\AppData\Local'):
        raise RuntimeError('run_on_registered_windows_pc_as_tom')
    if ctypes.windll.shell32.IsUserAnAdmin():raise RuntimeError('normal_nonadministrator_terminal_required')
    archive=Path(__file__).parent/'questlog-worker-runtime-20261121-automation01.zip'
    if archive.is_symlink() or sha(archive)!=RUNTIME_SHA256:raise RuntimeError('runtime_archive_changed')
    base=Path(os.environ['LOCALAPPDATA'])/'QuestLogNativePreparation'/'20261121-automation01'
    report={'schema':'questlog.windows-worker-runtime-preparation.v1','roles':{},'services_changed':False,
        'registration_changed':False,'model_turn_started':False,'runtime_sha256':RUNTIME_SHA256}
    members={}
    for role,(worker,allowed) in ROLES.items():
        try:
            command=scheduled_task_command(worker)
            action=json.loads(subprocess.check_output(['powershell.exe','-NoProfile','-NonInteractive','-Command',command],
                text=True,stderr=subprocess.DEVNULL,timeout=20))
            original,pin,old=task_config(action,worker,allowed)
            python=Path(old['windowless_python']).with_name('python.exe')
            subprocess.run([str(python),'-I','-B','-c','import cryptography,jsonschema'],capture_output=True,check=True,timeout=20)
            runtime=base/role/'runtime';stage(archive,runtime)
            output=base/role/'config';state=base/role/'state'
            result=subprocess.run([str(python),'-I','-B',str(runtime/'scripts/run_questlog_executor.py'),'upgrade-config',
                '--old-config',str(original),'--old-sha256',pin,'--output',str(output),'--state',str(state),'--preflight'],
                capture_output=True,text=True,timeout=180)
            (base/role/'preflight-output.txt').write_text(result.stdout,encoding='utf-8')
            if result.returncode:raise RuntimeError('native_upgrade_or_preflight_failed_preserve_role_output')
            config=json.loads((output/'config.json').read_text());proof=json.loads((state/'native-sandbox-proof.json').read_text())
            if config['source_roots']!=old['source_roots'] or config['profile']['allowed_actions']!=old['profile']['allowed_actions']:
                raise RuntimeError('permissions_changed_refused')
            if proof['configuration_sha256']!=sha(output/'config.json') or proof.get('command_cancellation_verified') is not True:
                raise RuntimeError('matched_native_proof_required')
            for label,path in [('registration',output/'registration.proposed.json'),('proof',state/'native-sandbox-proof.json')]:
                members[role+'/'+label+'.json']=path.read_bytes()
            report['roles'][role]={'state':'native_prepared_not_activated','worker_id':worker,'config_path':str(output/'config.json'),
                'old_config_sha256':pin,'config_sha256':sha(output/'config.json'),
                'proof_sha256':sha(state/'native-sandbox-proof.json'),'checks':proof['checks']}
        except Exception as error:
            # No subprocess stderr, configuration contents or credentials are exported.
            report['roles'][role]={'state':'blocked_preserved','reason':str(error)[:150] if isinstance(error,RuntimeError) else type(error).__name__}
    members['report.json']=(json.dumps(report,sort_keys=True,indent=2)+'\n').encode()
    buffer=io.BytesIO()
    with zipfile.ZipFile(buffer,'w',zipfile.ZIP_DEFLATED) as z:
        for name,raw in members.items():z.writestr(name,raw)
    base.mkdir(parents=True,exist_ok=True)
    target=base/('WINDOWS-WORKER-AUTOMATION-PROOFS-20261121-'+uuid.uuid4().hex+'.zip')
    with target.open('xb') as f:f.write(buffer.getvalue())
    from collect_native_worker_status import send,DESTINATIONS
    deliveries={}
    for team,(host,destination) in DESTINATIONS.items():
        try:deliveries[team]=send(target,Path(os.environ['USERPROFILE'])/'.ssh/config',host,destination)
        except Exception as error:deliveries[team]={'delivered':False,'reason':type(error).__name__}
    print(json.dumps({'status':'windows_worker_preparation_finished','roles':report['roles'],
        'deliveries':deliveries,'installed':False,'services_changed':False}))

if __name__=='__main__':main()
