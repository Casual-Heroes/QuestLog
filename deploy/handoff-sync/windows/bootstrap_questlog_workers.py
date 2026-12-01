"""Explicit current-user bootstrap; no new keys, chats, remote access or app installs.

The reviewed device adapters remain review-only. This installer does not elevate
their actions or pretend that an unverified development harness is available.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

VERSION='20261115-worker-bootstrap01'
EXPECTED={
    'desktop':('dc35a511-4fd2-44a8-bc44-982e1ac947ff','01a1df7a-c9ff-7693-b89d-e899b151c864',r'G:\OneDrive\MeldTools\.worktrees\alfador-desktop-dispatcher'),
    'addon':('eae780be-d69d-49b8-91da-9d23d1a33e28','01a1df7e-1698-7702-a00a-2af8551bb24d',r'G:\OneDrive\MeldTools\.worktrees\alfador-ffxiv-dispatcher-20261115')}
TASKS={'desktop':'QuestLog Desktop Worker','addon':'QuestLog Addon Worker'}

def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def verify_tree(root,manifest):
    if not isinstance(manifest,dict) or not 1<=len(manifest)<=100:raise ValueError('invalid_source_manifest')
    for relative,pin in manifest.items():
        path=Path(relative)
        if path.is_absolute() or '..' in path.parts or '\\' in relative or ':' in relative:raise ValueError('unsafe_manifest_path')
        target=root/path
        if not isinstance(pin,str) or len(pin)!=64 or any(c not in '0123456789abcdef' for c in pin):raise ValueError('invalid_source_pin')
        if any(p.is_symlink() for p in (target,*target.parents)):raise ValueError('linked_source_refused')
        if not target.is_file() or target.stat().st_size>262144 or digest(target)!=pin:raise ValueError('source_pin_mismatch:'+relative)

def check_profile(profile,team):
    worker,chat,worktree=EXPECTED[team]
    if profile.get('worker_id')!=worker or profile.get('chat_id')!=chat or profile.get('worktree')!=worktree or profile.get('team')!=team:
        raise ValueError('existing_exact_worker_binding_required:'+team)
    if profile.get('recipes')!={} or profile.get('verification_sha256') is not None:raise ValueError('review_pilot_profile_changed:'+team)

def powershell(script):
    import base64
    command=base64.b64encode(script.encode('utf-16-le')).decode()
    return subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-EncodedCommand',command],check=True,capture_output=True,text=True,timeout=60)

def quote(value):return "'"+str(value).replace("'","''")+"'"

def paths():
    if sys.platform!='win32':raise RuntimeError('run_once_on_registered_windows_device')
    local=Path(os.environ['LOCALAPPDATA'])
    if local!=Path(r'C:\Users\Tom\AppData\Local'):raise RuntimeError('existing_windows_owner_required_no_key_migration')
    return local,local/'QuestLogWorkerRuntime'/VERSION

def install():
    local,destination=paths();source=Path(__file__).resolve().parent
    manifest=json.loads((source/'bootstrap-manifest.json').read_text(encoding='utf-8'))
    verify_tree(source,manifest)
    if destination.exists():
        verify_tree(destination,manifest)
    else:
        destination.parent.mkdir(parents=True,exist_ok=True)
        staging=destination.with_name(destination.name+'.preparing')
        if staging.exists():raise RuntimeError('interrupted_bootstrap_requires_review_preserve_existing_files')
        staging.mkdir()
        for name in manifest:
            target=staging/name;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(source/name,target)
        shutil.copyfile(source/'bootstrap-manifest.json',staging/'bootstrap-manifest.json')
        staging.rename(destination)
    # These are existing owner-only state files, never copied to the exchange.
    profiles={'desktop':local/'QuestLogDesktopWorker/registration.json',
              'addon':local/'Alfador/AddonDispatcherDevelopment/public-registration.json'}
    python_desktop=subprocess.check_output(['py','-3','-c','import sys;print(sys.executable)'],text=True,timeout=20).strip()
    python_addon=r'G:\OneDrive\MeldTools\migration_artifacts\addon-worker-20261115\runtime-venv\Scripts\python.exe'
    for team,path in profiles.items():
        if path.is_symlink() or not path.is_file():raise RuntimeError('existing_registration_missing:'+team)
        check_profile(json.loads(path.read_text(encoding='utf-8')),team)
    # Native synthetic checks run before any scheduled task is installed.
    subprocess.run([python_desktop,'-B','test_adapter.py'],cwd=destination/'desktop',check=True,timeout=120)
    subprocess.run([python_desktop,'-B',str(destination/'test_desktop_header.py'),str(destination/'desktop')],check=True,timeout=30)
    subprocess.run([python_addon,'-B','-m','unittest','discover','-s',str(destination/'addon/tools/dispatcher'),'-p','test_*.py'],cwd=destination/'addon',check=True,timeout=120)
    # Stage only the exact public canary, never a save or arbitrary received file.
    root=Path(EXPECTED['addon'][2])/'worker-inputs';root.mkdir(exist_ok=True)
    canary=destination/'ADDON-READONLY-CANARY-20261115.txt';target=root/canary.name
    if target.exists() and digest(target)!=digest(canary):raise RuntimeError('existing_public_canary_changed')
    if not target.exists():shutil.copyfile(canary,target)
    index=root/'artifact-index.json'
    values=json.loads(index.read_text(encoding='utf-8')) if index.exists() else {}
    pin=digest(canary)
    if pin in values and Path(values[pin]).resolve()!=target.resolve():raise RuntimeError('existing_artifact_map_requires_review')
    values[pin]=str(target)
    if not index.exists():index.write_text(json.dumps(values,indent=2),encoding='utf-8')
    elif json.loads(index.read_text(encoding='utf-8'))!=values:raise RuntimeError('existing_artifact_map_missing_canary_preserved_for_review')
    config={'desktop_python':python_desktop,'addon_python':python_addon,'addon_profile':str(profiles['addon'])}
    config_path=destination/'native-config.json'
    if config_path.exists() and json.loads(config_path.read_text())!=config:raise RuntimeError('runtime_config_changed')
    if not config_path.exists():config_path.write_text(json.dumps(config),encoding='utf-8')
    # The owner invokes this bootstrap locally. Reuse the existing Windows -> B
    # SSH route; do not enable incoming SSH/WinRM or move authentication files.
    ssh=['ssh','-F',r'C:\Users\Tom\.ssh\config','-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','ConnectTimeout=10','alfador']
    remote='/home/ryven/alfador-migration/worker-bootstrap-20261115-v1/install_core_worker.py'
    expected=(destination/'CORE-INSTALLER.sha256').read_text().strip()
    result=subprocess.run([*ssh,'sha256sum -- '+remote],check=True,capture_output=True,text=True,timeout=30)
    if not result.stdout.split() or result.stdout.split()[0]!=expected:raise RuntimeError('core_bootstrap_hash_mismatch')
    subprocess.run([*ssh,'/usr/bin/python3 -B '+remote+' --install'],check=True,timeout=180)
    for team,task in TASKS.items():
        arguments='"'+str(destination/'Run-QuestLogWorkerHidden.vbs')+'" "'+python_desktop+'" "'+str(destination/Path(__file__).name)+'" '+team
        script="$ErrorActionPreference='Stop'; $name="+quote(task)+"; if(Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue){throw 'Existing task preserved; review its definition before replacement'}; "
        script+="$action=New-ScheduledTaskAction -Execute "+quote(str(Path(os.environ['SystemRoot'])/'System32/wscript.exe'))+" -Argument "+quote(arguments)+" -WorkingDirectory "+quote(destination)+"; "
        script+="$trigger=New-ScheduledTaskTrigger -Once -At (Get-Date).AddSeconds(10) -RepetitionInterval (New-TimeSpan -Minutes 1); "
        script+="$principal=New-ScheduledTaskPrincipal -UserId ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited; "
        script+="$settings=New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -Hidden -ExecutionTimeLimit (New-TimeSpan -Minutes 15); "
        script+="Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Principal $principal -Settings $settings | Out-Null"
        powershell(script)
    print(json.dumps({'status':'two_current_user_worker_tasks_installed','tasks':list(TASKS.values()),
        'scope':'existing_review_only_adapters_plus_verified_core_review_service','native_canary_acceptance':'pending_actual_signed_windows_completion',
        'app_installs':False,'services_restarted':False,'keys_or_chat_bindings_changed':False}))

def pump(team):
    _,root=paths();verify_tree(root,json.loads((root/'bootstrap-manifest.json').read_text()))
    halt=root/(team+'-halt.json')
    if halt.exists():return
    config=json.loads((root/'native-config.json').read_text());cwd=root/team
    if team=='desktop':command=[config['desktop_python'],'-B',str(cwd/'controller.py'),'--seconds','300']
    else:
        command=[config['addon_python'],'-B',str(cwd/'tools/dispatcher/foreground_once.py'),
            '--profile',config['addon_profile'],'--openapi',str(cwd/'contracts/dispatcher.openapi.json'),
            '--codex',r'C:\Users\Tom\.vscode-oss\extensions\openai.chatgpt-26.1021.22027-win32-x64\bin\windows-x86_64\codex.exe',
            '--artifact-index',str(Path(EXPECTED['addon'][2])/'worker-inputs/artifact-index.json'),
            '--results',str(Path(EXPECTED['addon'][2])/'worker-results')]
    # Existing native controllers own their durable journal, exact turn, locks,
    # live authority and cancellation. Do not start a second copy or steer chats.
    try:
        result=subprocess.run(command,cwd=cwd,capture_output=True,text=True,encoding='utf-8',timeout=660,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        if len(result.stdout.encode())>65536:raise RuntimeError('bounded_worker_output_required')
        reports=[]
        for line in result.stdout.splitlines():
            try:value=json.loads(line)
            except ValueError:continue
            if isinstance(value,dict):reports.append(value)
        blocked=result.returncode!=0 or not reports or any(r.get('worker_status')=='blocked' or r.get('state')=='blocked' for r in reports)
        status={'team':team,'at':int(time.time()),'state':'blocked' if blocked else 'controller_pass_finished',
            'returncode':result.returncode,'details':'Check this worker journal and QuestLog task receipts; no blind restart after a block.'}
        if blocked:halt.write_text(json.dumps(status),encoding='utf-8')
        (root/(team+'-status.json')).write_text(json.dumps(status),encoding='utf-8')
    except Exception as error:
        halt.write_text(json.dumps({'team':team,'state':'blocked','error_type':type(error).__name__}),encoding='utf-8')
        raise

def main():
    parser=argparse.ArgumentParser();group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--install',action='store_true');group.add_argument('--pump',choices=tuple(EXPECTED))
    args=parser.parse_args()
    if args.install:install()
    else:pump(args.pump)

if __name__=='__main__':main()
