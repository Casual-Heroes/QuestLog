#!/usr/bin/env python3
"""One local Windows preparation/diagnostic pass; no installs or key exports.

Uses only the already identified MYTHIC/Tom configurations and outbound SSH.
Never starts/stops a task, replaces a thread, installs an app or raises privileges.
"""
import argparse,hashlib,json,os,re,subprocess,sys,uuid,zipfile
from pathlib import Path

ARCHIVE='questlog-native-operator-wait-20261116-candidate11.zip'
ROLES={
 'ffxiv':{'worker':'eae780be-d69d-49b8-91da-9d23d1a33e28',
   'config':r'G:\OneDrive\MeldTools\migration_artifacts\ffxiv-native-executor-20261116-candidate02\ffxiv-config\config.json',
   'sha256':'5e6d75005576c4a3890d023b49d1eabf66a964fa4c02f374ee9c5e94267b23c0'},
 'wow':{'worker':'520cc8a3-2977-42c7-a9fe-0b65c044bc9d',
   'config':r'G:\Projects\Alfador-WoW\native-config\20261116-candidate02\config.json',
   'sha256':'3813e5124ad6c7e47c012a50314ce5df65b86e6abbb7141ecca90c2a57a5654e'}}

def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def clean_file(path):
    path=Path(path)
    if not path.is_file() or any(p.is_symlink() or getattr(p,'is_junction',lambda:False)() for p in (path,*path.parents)):
        raise RuntimeError('regular_local_file_required')
    return path

def verify_archive(path,pin):
    if not isinstance(pin,str) or not re.fullmatch('[a-f0-9]{64}',pin) or sha(clean_file(path))!=pin:raise RuntimeError('runtime_archive_hash_mismatch')
    with zipfile.ZipFile(path) as archive:
        entries=archive.infolist()
        if len(entries)>200 or sum(e.file_size for e in entries)>8*1024*1024:raise RuntimeError('bounded_runtime_archive_required')
        names=[e.filename for e in entries]
        if len(names)!=len(set(names)):raise RuntimeError('duplicate_archive_members')
        manifest={}
        for line in archive.read('MANIFEST.sha256').decode().splitlines():
            pin,name=line.split('  ',1)
            parts=Path(name).parts
            if Path(name).is_absolute() or '..' in parts or '\\' in name or ':' in name:raise RuntimeError('unsafe_archive_path')
            if hashlib.sha256(archive.read(name)).hexdigest()!=pin:raise RuntimeError('member_hash_mismatch')
            manifest[name]=pin
        return manifest

def stage(path,target,manifest):
    with zipfile.ZipFile(path) as archive:
        for name,pin in manifest.items():
            if not name.startswith('native-runtime/'):continue
            dest=target/name.removeprefix('native-runtime/')
            if any(p.is_symlink() or getattr(p,'is_junction',lambda:False)() for p in (dest,*dest.parents)):
                raise RuntimeError('linked_runtime_target')
            if dest.exists():
                if sha(clean_file(dest))!=pin:raise RuntimeError('existing_runtime_collision_preserved')
            else:
                dest.parent.mkdir(parents=True,exist_ok=True)
                with dest.open('xb') as stream:stream.write(archive.read(name))

def run(command):
    completed=subprocess.run(command,capture_output=True,text=True,timeout=120)
    if completed.returncode:
        reason='local_preparation_failed'
        for line in completed.stdout.splitlines():
            try:value=json.loads(line)
            except ValueError:continue
            code=value.get('reason') if isinstance(value,dict) else None
            if isinstance(code,str) and re.fullmatch('[a-zA-Z0-9_,-]{1,180}',code):reason=code
        raise RuntimeError(reason)

def safe_bytes(raw):
    if len(raw)>131072:raise RuntimeError('bounded_source_required')
    if re.search(rb'-----BEGIN [A-Z ]*PRIVATE KEY-----|github_pat_[A-Za-z0-9_]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|sk_live_[A-Za-z0-9]{16,}|(?i:password|api[_-]?key|access[_-]?token)[\x22\x27]?\s*[:=]\s*[\x22\x27][^\x22\x27\r\n]{20,}',raw):
        raise RuntimeError('source_withheld_possible_secret')
    return raw

def safe_source(path):return safe_bytes(clean_file(path).read_bytes())

def main():
    p=argparse.ArgumentParser();p.add_argument('--prepare',required=True,action='store_true');p.parse_args()
    if os.name!='nt' or Path(os.environ.get('LOCALAPPDATA',''))!=Path(r'C:\Users\Tom\AppData\Local'):
        raise RuntimeError('Run on the registered Windows development PC as Tom; not on the laptop or as Administrator.')
    import ctypes
    if ctypes.windll.shell32.IsUserAnAdmin():raise RuntimeError('Use a normal non-Administrator PowerShell window; no elevation is needed.')
    home=Path(__file__).resolve().parent;archive=home/ARCHIVE
    input_=json.loads(clean_file(home/'WINDOWS-PREPARATION-INPUT.json').read_text())
    if set(input_)!={'schema','archive','sha256'} or input_['schema']!='questlog.windows-preparation-input.v1' or input_['archive']!=ARCHIVE:
        raise RuntimeError('exact_bootstrap_input_required')
    manifest=verify_archive(archive,input_['sha256'])
    python=clean_file(r'G:\OneDrive\MeldTools\migration_artifacts\addon-worker-20261115\runtime-venv\Scripts\python.exe')
    run([str(python),'-I','-B','-c','import cryptography,jsonschema'])
    base=Path(os.environ['LOCALAPPDATA'])/'QuestLogNativePreparation'/'20261116-candidate11'
    members={};report={'schema':'questlog.windows-native.preparation.v1','status':'preparation_not_installation',
        'runtime_sha256':input_['sha256'],'roles':{},'apps_or_tasks_changed':False,'keys_exported':False,'permissions_changed':False}
    for role,spec in ROLES.items():
        print('Preparing '+role+' native proof; existing application and worker stay untouched.',flush=True)
        try:
            original=clean_file(spec['config'])
            if sha(original)!=spec['sha256']:raise RuntimeError('original_configuration_changed_do_not_guess')
            old=json.loads(original.read_text(encoding='utf-8-sig'))
            if old['profile']['worker_id']!=spec['worker']:raise RuntimeError('exact_role_identity_required')
            runtime=base/role/'runtime';stage(archive,runtime,manifest)
            output=base/role/'config';state=base/role/'state'
            if not (output/'config.json').exists():
                run([str(python),'-I','-B',str(runtime/'scripts/run_questlog_executor.py'),'upgrade-config',
                    '--old-config',str(original),'--old-sha256',spec['sha256'],'--output',str(output),'--state',str(state)])
            config=clean_file(output/'config.json');value=json.loads(config.read_text());pin=sha(config)
            if value['profile']['worker_id']!=spec['worker'] or Path(value['runtime_dir'])!=runtime:
                raise RuntimeError('prepared_role_binding_changed')
            run([str(python),'-I','-B',str(runtime/'scripts/run_questlog_executor.py'),'preflight','--config',str(config),'--sha256',pin])
            for label,path in (('registration',output/'registration.proposed.json'),('proof',state/'native-sandbox-proof.json')):
                members[role+'/'+label+'.json']=clean_file(path).read_bytes()
            report['roles'][role]={'state':'native_proof_prepared_not_registered_or_installed','config_sha256':pin,
                'config_path':str(config),'allowed_actions':value['profile']['allowed_actions'],
                'recipes':list(value['profile']['recipes']),'project_check_acceptance':'not_established_by_sandbox_proof'}
        except Exception as error:
            reason=str(error) if isinstance(error,RuntimeError) else type(error).__name__
            report['roles'][role]={'state':'blocked_local_preparation','reason':reason[:180]}
    # The Desktop developer has not supplied a prepared native configuration.
    # Capture only public profile/project metadata to finish its real check map.
    desktop={}
    for label,path in (('registration',Path(r'C:\Users\Tom\AppData\Local\QuestLogDesktopWorker\registration.json')),
        ('project',Path(r'G:\OneDrive\MeldTools\.worktrees\alfador-desktop-dispatcher\package.json'))):
        try:
            value=json.loads(clean_file(path).read_text(encoding='utf-8-sig'))
            if label=='registration':
                if value.get('worker_id')!='dc35a511-4fd2-44a8-bc44-982e1ac947ff':raise RuntimeError('desktop_identity_mismatch')
                members['desktop/registration.json']=(json.dumps(value,sort_keys=True)+'\n').encode()
            else:
                desktop['project_scripts']={k:v for k,v in value.get('scripts',{}).items() if k in ('typecheck','test','lint','build')}
        except Exception as error:desktop[label+'_error']=type(error).__name__
    report['roles']['desktop']={'state':'native_configuration_and_check_map_required',**desktop}
    # Exact failing FFXIV fixture/source references, never saves or user state.
    ffxiv=Path(r'G:\OneDrive\MeldTools\.worktrees\alfador-ffxiv-dispatcher-20261115')
    sources=[ffxiv/'tests/Alfa.Ffxiv.Tests/Program.cs']
    folder=ffxiv/'src/Alfa.Ffxiv.Observations'
    if folder.is_dir():sources += list(folder.glob('*.cs'))[:40]
    for source in sources:
        try:
            raw=safe_source(source)
            if source.name=='Program.cs' or b'LocalObservationPipe' in raw:members['ffxiv-source/'+source.name]=raw
        except Exception as error:report.setdefault('withheld_sources',[]).append({'name':source.name,'reason':type(error).__name__})
    members['report.json']=(json.dumps(report,sort_keys=True,indent=2)+'\n').encode()
    import io
    buffer=io.BytesIO()
    with zipfile.ZipFile(buffer,'w',zipfile.ZIP_DEFLATED) as bundle:
        for name,raw in members.items():bundle.writestr(name,safe_bytes(raw))
        bundle.writestr('MANIFEST.sha256',''.join(hashlib.sha256(raw).hexdigest()+'  '+name+'\n' for name,raw in sorted(members.items())))
    raw=buffer.getvalue();pin=hashlib.sha256(raw).hexdigest();name='executor-windows-preparation-20261116-'+uuid.uuid4().hex+'.zip'
    runtime=base/'delivery-runtime';stage(archive,runtime,manifest);sys.path.insert(0,str(runtime))
    from questlog_executor.delivery import Delivery
    ssh=clean_file(r'C:\Windows\System32\OpenSSH\ssh.exe');scp=clean_file(r'C:\Windows\System32\OpenSSH\scp.exe')
    delivery=Delivery({'spool':str(base/'outbox'),'ssh':str(ssh),'ssh_sha256':sha(ssh),'scp':str(scp),'scp_sha256':sha(scp),
        'ssh_config':r'C:\Users\Tom\.ssh\config','host':'chcmty','destination':'/home/fulldata/ServerHandoffs/inbox'})
    description={'schema':'questlog.handoff-review-description.v1','artifact_sha256':pin,'handoff_id':name[:-4],
        'title':'Windows native preparation results — not installed','summary':'Local sandbox proofs and exact remaining check-map/source issues. No application or worker was installed.',
        'publisher':'Windows local preparation / Tom','recipients':['server-a'],'kind':'report','requested_action':'review_only','target':'server_a',
        'install_location':'No installation. Prepared role runtimes remain outside worktrees.',
        'changes':['Public native proofs/profile evidence and bounded FFXIV test-source evidence only.'],
        'prerequisites':[],'restart_impact':'None. Existing apps/tasks were not stopped.','rollback':'No runtime activation occurred; preserve prepared evidence.',
        'reported_status':'prepared_not_installed','related':[],'proposed_command':'Server A: review exact native proof and check-map evidence, finish role setup, and prepare precise installation requests. Do not install this diagnostic archive.'}
    delivery.publish(name+'.review.json',(json.dumps(description,sort_keys=True,indent=2)+'\n').encode())
    if delivery.publish(name,raw)!=pin:raise RuntimeError('preparation_result_delivery_not_verified')
    print(json.dumps({'status':'windows_preparation_delivered_to_server_a','artifact':name,'sha256':pin,
        'roles':report['roles'],'installed':False,'no_manual_file_relay_required':True}),flush=True)

if __name__=='__main__':
    try:main()
    except Exception as error:
        reason=str(error) if isinstance(error,RuntimeError) else type(error).__name__
        print(json.dumps({'status':'windows_preparation_paused','reason':reason[:180],'installed':False}),flush=True)
        raise SystemExit(1)
