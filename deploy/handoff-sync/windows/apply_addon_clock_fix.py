"""Owner-applied clock fix; no scheduler/UAC changes and no unknown-turn replay."""
import argparse,hashlib,importlib.util,json,os,shutil,subprocess,sys,time,urllib.request
from pathlib import Path
from uuid import uuid4

ROOT_NAME='20261115-addon-path-repair01'
TASK_ID='13662c94-fdb9-4d50-b38c-e0c5ea0382c3'
DISPATCH_ID='51194760-9605-4d1b-b9a0-fb2ed3a176a8'
WORKER_ID='eae780be-d69d-49b8-91da-9d23d1a33e28'
CHAT_ID='01a1df7e-1698-7702-a00a-2af8551bb24d'
PYTHON=Path(r'G:\OneDrive\MeldTools\migration_artifacts\addon-worker-20261115\runtime-venv\Scripts\python.exe')
OLD_MANIFEST='9b6eca2e963c80641d18cc43cfb47f1721a98937c952cfe80061f5f5b692b693'
REPAIR_PINS={
 'bootstrap_questlog_workers.py':'5a36a6be6755a8d8dfa8ad2996c60eee4025e4d8f7cf232a76459f078d901cc7',
 'addon/tools/dispatcher/rpc.py':'e780c80bc95b4a18268c7b420a6098001283f9788f92d187e326ac87be8d6e29',
 'addon/tools/dispatcher/adapter.py':'4941896a972724735141f04a5895b1f7390f2937807e7253e9cdd182ea91cd0b',
 'addon/tools/dispatcher/test_adapter.py':'2123a583501cfd88f3345686ad086807adbdda037095c4e185cbd1eaf154eade'}
FILES={'bootstrap_questlog_workers.py','addon/tools/dispatcher/transport.py','addon/tools/dispatcher/rpc.py',
       'addon/tools/dispatcher/foreground_once.py','addon/tools/dispatcher/test_transport.py'}

def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()

def verify_files(root,pins):
    for name,pin in pins.items():
        relative=Path(name)
        if relative.is_absolute() or '..' in relative.parts or ':' in name or '\\' in name:raise RuntimeError('unsafe_source_name')
        path=root/relative
        if any(parent.is_symlink() for parent in (path,*path.parents) if parent!=root.parent) or not path.is_file() or digest(path)!=pin:raise RuntimeError('source_changed_preserved:'+name)

def require_never_started(active,current):
    if not isinstance(active,dict) or active.get('phase')!='reserved' or active.get('turn_id') is not None:
        raise RuntimeError('original_turn_may_have_started_reconcile_do_not_retry')
    previous=active.get('task',{})
    if current.get('id')!=TASK_ID or current.get('dispatch_id')!=DISPATCH_ID or current.get('chat_id')!=CHAT_ID or current.get('worker_id')!=WORKER_ID:
        raise RuntimeError('wrong_reserved_task_preserved')
    if current.get('turn_id') is not None or current.get('started_at') is not None or current.get('state') not in ('dispatched_to_chat','reconcile_required'):
        raise RuntimeError('task_outcome_requires_original_turn_review')
    for name in ('id','dispatch_id','worker_id','chat_id','binding_digest','instructions_digest','artifact_sha256','lease_id','fence'):
        if previous.get(name)!=current.get(name):raise RuntimeError('reservation_changed_preserved')

def rollback(root,payload):
    pins=json.loads((payload/'clock-source-manifest.json').read_text())
    verify_files(root,pins)
    backup=root/'clock-fix-backup01'
    prior=json.loads((backup/'bootstrap-manifest.json').read_text())
    verify_files(backup,{name:prior[name] for name in FILES})
    sys.path.insert(0,str(root/'addon/tools/dispatcher'))
    from foreground_once import single_pump
    state=Path(os.environ['LOCALAPPDATA'])/'Alfador/AddonDispatcherDevelopment'
    with single_pump(state/'pump.lock'):
        halt=root/'addon-halt.json'
        if not halt.exists():halt.write_text(json.dumps({'state':'blocked','reason':'owner_clock_fix_rollback'}))
        for name in FILES|{'bootstrap-manifest.json'}:
            target=root/name;temporary=target.with_name(target.name+'.rollback-prepared')
            if temporary.exists():raise RuntimeError('partial_rollback_preserved')
            shutil.copyfile(backup/name,temporary);os.replace(temporary,target)
    print(json.dumps({'status':'source_rolled_back_worker_halted','task_history_or_journal_restored':False,'scheduled_task_changed':False}))

def main():
    parser=argparse.ArgumentParser();mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--apply',action='store_true');mode.add_argument('--rollback',action='store_true');args=parser.parse_args()
    if sys.platform!='win32' or Path(os.environ['LOCALAPPDATA'])!=Path(r'C:\Users\Tom\AppData\Local'):raise RuntimeError('registered_windows_owner_required')
    if Path(sys.executable).resolve()!=PYTHON.resolve():
        if not PYTHON.is_file():raise RuntimeError('existing_addon_python_missing_no_dependency_install')
        raise SystemExit(subprocess.run([str(PYTHON),'-B',str(Path(__file__).resolve()),'--apply' if args.apply else '--rollback']).returncode)
    root=Path(os.environ['LOCALAPPDATA'])/'QuestLogWorkerRuntime'/ROOT_NAME
    payload=Path(__file__).resolve().parent;new_pins=json.loads((payload/'clock-source-manifest.json').read_text())
    if set(new_pins)!=FILES:raise RuntimeError('clock_fix_scope_changed')
    verify_files(payload/'overrides',new_pins)
    if args.rollback:return rollback(root,payload)
    receipt_file=root/'clock-fix-receipt.json'
    if receipt_file.exists():
        receipt=json.loads(receipt_file.read_text())
        verify_files(root,new_pins)
        print(json.dumps({**receipt,'already_applied':True}));return
    old=root.parent/'20261115-worker-bootstrap01'
    if digest(old/'bootstrap-manifest.json')!=OLD_MANIFEST:raise RuntimeError('original_manifest_changed')
    expected={**json.loads((old/'bootstrap-manifest.json').read_text()),**REPAIR_PINS}
    if json.loads((root/'bootstrap-manifest.json').read_text())!=expected:raise RuntimeError('runtime_manifest_changed_preserved')
    verify_files(root,expected)
    halt=root/'addon-halt.json'
    if not halt.is_file():raise RuntimeError('controller_must_be_halted_before_source_update')
    # Public capability probe only. No extra scope, cookie, proxy or fallback.
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*a,**k):return None
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    request=urllib.request.Request('https://questlog.casual-heroes.com/api/v1/questlog-dispatcher/manifest/',headers={'User-Agent':'QuestLog-FFXIV-Addon-Worker/0.1','Accept':'application/json'})
    with opener.open(request,timeout=15) as response:
        if response.headers.get('X-QuestLog-Validation-Clock')!='request-start-monotonic-v1':
            raise RuntimeError('server_clock_budget_not_live_restart_website_first_no_local_changes')
        raw=response.read(65537)
        if len(raw)>65536:raise RuntimeError('public_capability_reply_too_large')
        if not json.loads(raw).get('enabled'):raise RuntimeError('dispatcher_not_enabled')
    # Test the exact staged runtime before changing any installed source.
    subprocess.run([str(PYTHON),'-B','-m','unittest','discover','-s',str(payload/'test-runtime/addon/tools/dispatcher'),'-p','test_*.py'],cwd=payload/'test-runtime/addon',check=True,timeout=120)
    sys.path.insert(0,str(root/'addon/tools/dispatcher'))
    from transport import Client,Journal
    from secure_key import LocalSigner
    from foreground_once import single_pump
    state=Path(os.environ['LOCALAPPDATA'])/'Alfador/AddonDispatcherDevelopment'
    profile=json.loads((state/'public-registration.json').read_text())
    if profile['worker_id']!=WORKER_ID or profile['chat_id']!=CHAT_ID:raise RuntimeError('exact_addon_identity_required')
    journal=Journal(state/'operations.sqlite')
    try:
        with single_pump(state/'pump.lock'):
            client=Client(profile,LocalSigner(state/'worker-key.dpapi'),journal,json.loads((root/'addon/contracts/dispatcher.openapi.json').read_text()))
            active=journal.get('active')
            current=client.call('clock-repair-status:'+str(uuid4()),'status',{'task_id':TASK_ID})['task']
            require_never_started(active,current)
            # Preserve the original failure and every private journal row. The
            # source's durable reserved phase precedes any turn/start attempt.
            backup=root/'clock-fix-backup01'
            if backup.exists():raise RuntimeError('previous_clock_fix_staging_preserved_review_before_retry')
            backup.mkdir()
            for name in FILES|{'bootstrap-manifest.json'}:
                target=backup/name;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(root/name,target)
            for name in FILES:
                target=root/name;temporary=target.with_name(target.name+'.clock-fix-prepared')
                if temporary.exists():raise RuntimeError('partial_source_update_preserved')
                shutil.copyfile(payload/'overrides'/name,temporary);os.replace(temporary,target)
            manifest={**expected,**new_pins};temporary=root/'bootstrap-manifest.clock-fix-prepared.json'
            temporary.write_text(json.dumps(manifest,indent=2,sort_keys=True)+'\n');os.replace(temporary,root/'bootstrap-manifest.json')
            verify_files(root,manifest)
            failed=client.call('clock-repair-fail-before-start:'+TASK_ID,'report',{'task_id':TASK_ID,'lease_id':current['lease_id'],'fence':current['fence'],
                'status':'failed','summary':'Local authorization validation stopped in durable reserved phase before turn/start. Clock-offset validation defect repaired. Original dispatch retained; no model turn attempted or rerun.','evidence':None})['task']
            if failed['state']!='failed':raise RuntimeError('failure_receipt_not_accepted_leave_halted')
            journal.put('retired-before-start:'+TASK_ID,active)
            journal.put('active',None);journal.put('claim_label',None)
            os.replace(halt,backup/'prior-addon-halt.json')
            receipt={'status':'addon_clock_fix_applied','retired_task_id':TASK_ID,'retired_dispatch_id':DISPATCH_ID,'verified_local_phase':'reserved',
                'turn_start_attempted':False,'original_task_reexecuted':False,'task_failure_accepted':True,'scheduled_task_changed':False,'keys_or_grants_changed':False,
                'source_pins':new_pins,'next':'Existing scheduled worker can process separately queued corrected acceptance checks.'}
            receipt_file.write_text(json.dumps(receipt,indent=2));print(json.dumps(receipt))
    finally:journal.db.close()

if __name__=='__main__':
    try:main()
    except Exception as error:
        # Fixed codes only; do not copy API bodies, private journal or keys.
        code=str(error) if isinstance(error,RuntimeError) and len(str(error))<200 else type(error).__name__
        print(json.dumps({'status':'addon_clock_fix_not_complete','reason':code,'blind_retry_allowed':False}),flush=True)
        raise SystemExit(1)
