"""Owner-applied add-on controller repair only; never runs on received ACKs."""
import argparse,hashlib,importlib.util,json,os,re,shutil,subprocess,sys
from pathlib import Path
from uuid import uuid4

OLD='20261115-worker-bootstrap01'
NEW='20261115-addon-path-repair01'
OLD_MANIFEST='9b6eca2e963c80641d18cc43cfb47f1721a98937c952cfe80061f5f5b692b693'
BINARY=Path(r'C:\Users\Tom\AppData\Local\OpenAI\Codex\bin\14b838c1d074ff01\codex.exe')
BINARY_SHA='40ecc3d8b6899afd8f935a8cccb7d53ba41ffd7c199f679e186d30ddd0d0bf39'
TASK='QuestLog Addon Worker'
ADDON_PYTHON=Path(r'G:\OneDrive\MeldTools\migration_artifacts\addon-worker-20261115\runtime-venv\Scripts\python.exe')
OVERRIDES={'bootstrap_questlog_workers.py','addon/tools/dispatcher/rpc.py','addon/tools/dispatcher/adapter.py','addon/tools/dispatcher/test_adapter.py'}

def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()

def load_bootstrap(path):
    spec=importlib.util.spec_from_file_location('trusted_bootstrap',path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module

def ensure_addon_python(config):
    if Path(config.get('addon_python',''))!=ADDON_PYTHON or not ADDON_PYTHON.is_file():
        raise RuntimeError('existing_verified_addon_python_required_no_dependency_install')
    if Path(sys.executable).resolve()!=ADDON_PYTHON.resolve():
        result=subprocess.run([str(ADDON_PYTHON),'-B',str(Path(__file__).resolve()),'--apply'],check=False)
        raise SystemExit(result.returncode)

def prepare_runtime(old,new,payload,manifest,replacements,config,verify):
    revised={**manifest,**replacements}
    if new.exists():
        # Candidate01 can stop after native tests but before any task change.
        # Resume only its exact complete source/configuration, never overwrite.
        if new.is_symlink() or json.loads((new/'bootstrap-manifest.json').read_text())!=revised:
            raise RuntimeError('existing_partial_repair_manifest_changed_preserved')
        verify(new,revised)
        if json.loads((new/'native-config.json').read_text())!=config:
            raise RuntimeError('existing_partial_repair_config_changed_preserved')
        return
    new.mkdir()
    for name in manifest:
        target=new/name;target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(payload/'overrides'/name if name in replacements else old/name,target)
    (new/'bootstrap-manifest.json').write_text(json.dumps(revised,indent=2,sort_keys=True)+'\n')
    (new/'native-config.json').write_text(json.dumps(config))
    verify(new,revised)

def effective_readonly(value,profile):
    if value.get('thread',{}).get('id')!=profile['chat_id']:raise ValueError('wrong_addon_thread')
    if Path(value.get('cwd','')).resolve()!=Path(profile['worktree']).resolve():raise ValueError('wrong_effective_worktree')
    if value.get('approvalPolicy')!='never' or value.get('sandbox',{}).get('type')!='readOnly' or value['sandbox'].get('networkAccess',False):
        raise ValueError('effective_readonly_network_off_required')

def update_task_script(bootstrap,actual,new,updated):
    # Explicit Principal parameter set preserves the existing interactive,
    # limited-user identity and avoids selecting the User/Password overload.
    script="$ErrorActionPreference='Stop'; $step='inspect_task'; try { $name="+bootstrap.quote(TASK)+"; "
    script+="$current=Get-ScheduledTask -TaskName $name -TaskPath '\\'; "
    script+="if([string]$current.Principal.LogonType -ne 'Interactive' -or [string]$current.Principal.RunLevel -ne 'Limited'){throw 'Existing limited interactive principal required; no elevation allowed'}; "
    script+="$step='construct_action'; $action=New-ScheduledTaskAction -Execute "+bootstrap.quote(actual['Execute'])+" -Argument "+bootstrap.quote(updated)+" -WorkingDirectory "+bootstrap.quote(new)+"; "
    script+="$step='set_action'; Set-ScheduledTask -TaskName $name -TaskPath '\\' -Action $action -Principal $current.Principal | Out-Null; "
    script+="$step='enable_task'; Enable-ScheduledTask -TaskName $name -TaskPath '\\' | Out-Null; "
    script+="$step='start_task'; Start-ScheduledTask -TaskName $name -TaskPath '\\'; "
    script+="@{status='scheduler_update_succeeded';step='finished'} | ConvertTo-Json -Compress; "
    script+="} catch { @{status='scheduler_update_failed';step=$step;error_id=$_.FullyQualifiedErrorId;category=[string]$_.CategoryInfo.Category;hresult=$_.Exception.HResult;message=$_.Exception.Message} | ConvertTo-Json -Compress; exit 1 }"
    return script

def run_task_update(bootstrap,script,folder):
    try:
        result=bootstrap.powershell(script)
    except subprocess.CalledProcessError as error:
        # Store structured Windows diagnostics, not the huge encoded command or
        # any signer/key/config payload. The working reviewer can read this file.
        receipt={'status':'scheduler_update_failed','step':'before_structured_response','exit_code':error.returncode}
        for line in (error.stdout or '').splitlines():
            try:value=json.loads(line)
            except (ValueError,TypeError):continue
            if isinstance(value,dict) and value.get('status')=='scheduler_update_failed':
                receipt={key:value[key] for key in ('status','step','error_id','category','hresult','message') if key in value}
                if isinstance(receipt.get('message'),str):receipt['message']=receipt['message'][:1500]
        (folder/'scheduler-update-failure.json').write_text(json.dumps(receipt,indent=2))
        print(json.dumps(receipt),flush=True)
        raise RuntimeError('scheduled_task_update_failed_see_saved_diagnostic_no_reinstall') from None
    responses=[]
    for line in result.stdout.splitlines():
        try:responses.append(json.loads(line))
        except ValueError:continue
    if not any(isinstance(v,dict) and v.get('status')=='scheduler_update_succeeded' for v in responses):
        raise RuntimeError('scheduler_update_receipt_missing_verify_current_task_before_retry')

def apply():
    if sys.platform!='win32' or Path(os.environ['LOCALAPPDATA'])!=Path(r'C:\Users\Tom\AppData\Local'):
        raise RuntimeError('registered_windows_owner_required')
    root=Path(os.environ['LOCALAPPDATA'])/'QuestLogWorkerRuntime';old=root/OLD;new=root/NEW
    payload=Path(__file__).resolve().parent
    if digest(old/'bootstrap-manifest.json')!=OLD_MANIFEST:raise RuntimeError('original_bootstrap_manifest_changed')
    manifest=json.loads((old/'bootstrap-manifest.json').read_text())
    if digest(old/'bootstrap_questlog_workers.py')!=manifest['bootstrap_questlog_workers.py']:
        raise RuntimeError('original_bootstrap_source_changed')
    bootstrap=load_bootstrap(old/'bootstrap_questlog_workers.py')
    bootstrap.verify_tree(old,manifest)
    config=json.loads((old/'native-config.json').read_text())
    ensure_addon_python(config)
    replacements=json.loads((payload/'repair-manifest.json').read_text())
    if set(replacements)!=OVERRIDES:raise RuntimeError('repair_scope_changed')
    bootstrap.verify_tree(payload/'overrides',replacements)
    if not BINARY.is_file() or BINARY.is_symlink() or digest(BINARY)!=BINARY_SHA:raise RuntimeError('reviewed_windows_codex_missing_or_changed')
    args='"'+str(old/'Run-QuestLogWorkerHidden.vbs')+'" "'+config['desktop_python']+'" "'+str(old/'bootstrap_questlog_workers.py')+'" addon'
    updated='"'+str(new/'Run-QuestLogWorkerHidden.vbs')+'" "'+config['desktop_python']+'" "'+str(new/'bootstrap_questlog_workers.py')+'" addon'
    action=bootstrap.powershell("$ErrorActionPreference='Stop'; $t=Get-ScheduledTask -TaskName "+bootstrap.quote(TASK)+"; @{State=[string]$t.State; Actions=@($t.Actions | Select-Object Execute,Arguments,WorkingDirectory)} | ConvertTo-Json -Depth 4 -Compress")
    definition=json.loads(action.stdout)
    if len(definition['Actions'])!=1:raise RuntimeError('unexpected_existing_addon_task_actions')
    actual=definition['Actions'][0]
    known_action=(actual['Arguments']==args and Path(actual['WorkingDirectory'])==old) or (actual['Arguments']==updated and Path(actual['WorkingDirectory'])==new)
    if not known_action or Path(actual['Execute'])!=Path(os.environ['SystemRoot'])/'System32/wscript.exe':
        raise RuntimeError('existing_addon_task_changed_preserved')
    if definition['State']=='Running':raise RuntimeError('addon_controller_busy_wait_for_its_bounded_pass_no_forced_stop')
    # No source or approval history is removed. New controller version only.
    config.update(addon_codex=str(BINARY),addon_codex_sha256=BINARY_SHA)
    prepare_runtime(old,new,payload,manifest,replacements,config,bootstrap.verify_tree)
    addon=new/'addon/tools/dispatcher'
    subprocess.run([config['addon_python'],'-B','-m','unittest','discover','-s',str(addon),'-p','test_*.py'],cwd=new/'addon',check=True,timeout=120)
    # Same current-user signer and registration. No key, profile or grant change.
    sys.path.insert(0,str(addon))
    from transport import Client,Journal
    from secure_key import LocalSigner
    from rpc import CodexRpc
    state=Path(os.environ['LOCALAPPDATA'])/'Alfador/AddonDispatcherDevelopment'
    profile=json.loads((state/'public-registration.json').read_text())
    bootstrap.check_profile(profile,'addon')
    journal=Journal(state/'operations.sqlite')
    client=Client(profile,LocalSigner(state/'worker-key.dpapi'),journal,json.loads((new/'addon/contracts/dispatcher.openapi.json').read_text()))
    chat=None
    try:
        poll=client.call('repair-readonly-poll:'+str(uuid4()),'poll',{})
        if poll['worker']['binding_digest']!=hashlib.sha256(json.dumps({k:v for k,v in profile.items() if k not in ('enabled','verification_sha256')},sort_keys=True,separators=(',',':')).encode()).hexdigest():
            raise RuntimeError('server_worker_binding_mismatch')
        if any(t['dispatch_id'] is not None or t['state'] not in ('queued',) for t in poll['tasks']):raise RuntimeError('existing_dispatch_requires_original_turn_reconciliation')
        chat=CodexRpc(str(BINARY),profile['worktree'])
        resumed=chat.call('thread/resume',{'threadId':profile['chat_id'],'cwd':profile['worktree'],'sandbox':'read-only','approvalPolicy':'never','excludeTurns':True})
        effective_readonly(resumed,profile)
        servers=chat.call('mcpServerStatus/list',{})
        if servers.get('nextCursor') or any(s.get('tools') or s.get('resources') or s.get('resourceTemplates') for s in servers.get('data',[])):
            raise RuntimeError('external_tools_must_be_disabled')
    finally:
        if chat:chat.close()
        journal.db.close()
    # Only now change this one existing limited-user scheduled task. Desktop and
    # Core are neither reinstalled nor restarted. Prior halt file stays intact.
    backup=new/'previous-addon-task-action.json'
    if not backup.exists():backup.write_text(json.dumps(actual,indent=2))
    run_task_update(bootstrap,update_task_script(bootstrap,actual,new,updated),new)
    receipt={'status':'addon_worker_path_repaired','chat_id':profile['chat_id'],'worker_id':profile['worker_id'],
        'binary_sha256':BINARY_SHA,'native_exact_thread_readonly_resume_verified':True,'new_turn_started_by_preflight':False,
        'other_workers_changed':False,'keys_or_registrations_changed':False,'native_queue_acceptance':'pending_real_task_completion'}
    (new/'repair-receipt.json').write_text(json.dumps(receipt,indent=2));print(json.dumps(receipt))

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--apply',required=True,action='store_true');parser.parse_args();apply()
