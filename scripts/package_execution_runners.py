#!/usr/bin/env python3
"""Freeze actual native execution/runtime source and exact central integration."""
import argparse,ast,hashlib,json,os,re,subprocess,sys,zipfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','casualsite.settings')
import django;django.setup()
from questlog_dispatcher import contracts,workflow_contracts
from questlog_handoff_reviews.context import validate_descriptor
from scripts.security.check_staged_secrets import scan_lines
from scripts.package_dispatcher_workflow import fixtures

def raw(value):return (json.dumps(value,sort_keys=True,indent=2)+'\n').encode()
def sha(value):return hashlib.sha256(value).hexdigest()

def main():
    p=argparse.ArgumentParser();p.add_argument('--output',required=True,type=Path)
    for key in ('tests','mysql','browser','native'):p.add_argument('--'+key,required=True,type=Path)
    p.add_argument('--recovery',type=Path)
    a=p.parse_args();a.output.mkdir(parents=True,exist_ok=True)
    if any(a.output.iterdir()):raise ValueError('new_empty_output_required')
    log=a.tests.read_text();match=re.search(r'Ran (\d+) tests',log)
    if not match or '\nOK\n' not in log:raise ValueError('passing_tests_required')
    receipts={name:json.loads(getattr(a,name).read_text()) for name in ('mysql','browser','native')}
    if any(value['status']!='passed' for value in receipts.values()):raise ValueError('passing_receipts_required')
    files=sorted(str(path.relative_to(ROOT)) for directory in ('questlog_dispatcher','questlog_handoff_reviews','questlog_executor')
        for path in (ROOT/directory).glob('*.py'))
    files += ['app/management/commands/manage_questlog_dispatcher.py',
        'app/admin_operations/templates/questlog_web/partials/handoff_reviews.html',
        'app/questlog_web/static/questlog_web/handoff-reviews.20261116-simple03.js',
        'app/questlog_web/static/questlog_web/handoff-reviews.20261116-workflow01.css',
        'app/questlog_web/static/questlog_web/questlog-dispatcher.20261116-executor01.js',
        'scripts/run_questlog_executor.py','scripts/supervise_questlog_executor.py','scripts/test_executor_native_probe.py','scripts/audit_handoff_execution.py',
        'scripts/collect_handoff_review_assets.py','scripts/test_handoff_review_browser.py','scripts/test_handoff_review_browser.cjs',
        'scripts/verify_questlog_dispatcher_mysql.py','scripts/package_execution_runners.py',
        'deploy/handoff-sync/EXECUTION-RUNNERS-20261116.md']
    members={'source/'+name:(ROOT/name).read_bytes() for name in files}
    for path in (ROOT/'questlog_executor').glob('*.py'):
        if path.name=='tests.py' or path.name.startswith('test_'):continue
        members['native-runtime/questlog_executor/'+path.name]=path.read_bytes()
    for name in ('run_questlog_executor.py','supervise_questlog_executor.py','test_executor_native_probe.py'):
        members['native-runtime/scripts/'+name]=(ROOT/'scripts'/name).read_bytes()
    documents={'dispatcher.openapi.json':contracts.openapi(),'workflow.openapi.json':workflow_contracts.openapi()}
    for name,value in documents.items():
        members['contracts/'+name]=raw(value);members['native-runtime/contracts/'+name]=raw(value)
    members['native-runtime/requirements.txt']=b'cryptography>=41\njsonschema>=4.18\n'
    members['START-HERE.md']=(ROOT/'deploy/handoff-sync/EXECUTION-RUNNERS-20261116.md').read_bytes()
    members['SUPERSEDES.json']=raw({'schema':'questlog.native-executor.supersession.v1',
        'status':'candidate03_supersedes_candidate02_for_native_preflight',
        'superseded_artifact_sha256':'fb18bb557bc6a37a5dc96f1b67ab2a039c25e2382ddb184f52d35ee7dc2fc0f0',
        'reason':'Windows custom output cap incompatibility corrected, per-controller job cancellation and live proof added; approval readiness now rejects unlinked execution. Old decisions are retained, not replayed.',
        'execution_authorized':False})
    for name,value in receipts.items():members['receipts/'+name+'.json']=raw(value)
    if a.recovery:members['receipts/approval-recovery.json']=a.recovery.read_bytes()
    members['receipts/source-tests.txt']=a.tests.read_bytes()
    for name,value in fixtures().items():members['fixtures/'+name]=value
    pins={name:sha((ROOT/name).read_bytes()) for name in files};fingerprint=sha(raw(pins))
    receipt={'schema':'questlog.native-execution.source-readiness.v1','status':'runners_implemented_source_verified_native_rollout_required',
        'source_fingerprint':fingerprint,'source_sha256':pins,'git_head_context':subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip(),
        'unit_tests_passed':int(match.group(1)),'native_linux_sandbox_and_disposable_install_verified':True,
        'real_installer_and_independent_verifier_process_tests':True,'innodb_verified':True,'browser_verified':True,
        'model_generation_in_cycle_tests':'synthetic','live_model_implementation_or_owner_product_install_acceptance':False,
        'windows_native_verification':'pending_on_each_registered_device','live_all_workers_enabled':False,
        'registered_production_actions_or_recipes_changed':False,'services_restarted':False,'commit_or_push_performed':False,
        'remaining_operator_steps':['exact local checks/artifact/recipe configuration and native preflight',
            'owner-reviewed per-role runtime upgrade and exact public registration',
            'operator website restart after central source review',
            'foreground disposable acceptance and explicit current-user launcher install'],
        'runner_implementation_still_required':False}
    members['SOURCE-READINESS.json']=raw(receipt)
    for name,value in members.items():
        text=value.decode()
        if scan_lines((name,i,line) for i,line in enumerate(text.splitlines(),1)):raise ValueError('secret_scan_failed:'+name)
        if name.endswith('.py'):ast.parse(text,filename=name)
    manifest={name:sha(value) for name,value in members.items()}
    members['MANIFEST.sha256']=''.join(pin+'  '+name+'\n' for name,pin in sorted(manifest.items())).encode()
    archive=a.output/'questlog-native-execution-runners-20261116-candidate03.zip'
    with zipfile.ZipFile(archive,'x',compression=zipfile.ZIP_DEFLATED) as z:
        for name,value in members.items():z.writestr(name,value)
    with zipfile.ZipFile(archive) as z:
        if any(sha(z.read(name))!=pin for name,pin in manifest.items()):raise ValueError('archive_verification_failed')
    archive_pin=sha(archive.read_bytes());archive.with_name(archive.name+'.sha256').write_text(archive_pin+'  '+archive.name+'\n')
    def describe(path,target,action,title,summary,command):
        value={'schema':'questlog.handoff-review-description.v1','artifact_sha256':sha(path.read_bytes()),
            'handoff_id':path.stem[:100],'title':title,'summary':summary,'publisher':'Server A / QuestLog',
            'recipients':['server-b-core','windows-desktop','ffxiv-addon','wow-addon'],'kind':'documentation','requested_action':'review_only',
            'target':target,'install_location':'Native runtime outside model-writable worktrees; see exact role binding and START-HERE.md.',
            'changes':['Supplied real execution engine, independent command checks, durable procedure receipts and file installer/verifier/rollback.',
                'Native sandbox preflight, current-user launcher, rejection planning and cross-device pending approval.',
                'Do not implement another runner or install any received product without its own exact approval.'],
            'prerequisites':['Verify archive and member SHA256 values; review SOURCE-READINESS.json.',
                'Prepare exact role configuration, real project checks and recipe pins; run the supplied native preflight.',
                'Review outstanding original tasks; obtain owner approval before changing registration or launcher.'],
            'restart_impact':'No product service restart is included. Only explicit worker launcher install starts its own runtime. Website restart remains operator-controlled.',
            'rollback':'Disable only this new worker launcher and new claims. Preserve keys, journals, unknown executions and histories. Restore prior registration only as a new reviewed revision.',
            'reported_status':'real_runner_source_verified_not_installed_on_workers','related':[
                {'artifact_sha256':'fb18bb557bc6a37a5dc96f1b67ab2a039c25e2382ddb184f52d35ee7dc2fc0f0',
                 'label':'Candidate02 preflight blocked on Windows — corrected by candidate03'}], 'proposed_command':command}
        validate_descriptor(value,value['artifact_sha256']);path.with_name(path.name+'.review.json').write_bytes(raw(value))
    describe(archive,'server_a','review_only','Corrected native runner and approval recovery — not an installation request',
        'Actual runnable native code and matched central source. '+str(match.group(1))+' source tests, InnoDB/browser receipts and Linux sandboxed install/verify/rollback. Per-device native setup/approval is still required.',
        'Review START-HERE.md and source identity; review current central diff, run packaged checks and collect versioned assets. No blind copy over unrelated source. Owner performs website restart. No implicit worker or product activation.')
    for role,target,label in (('core','server_b','CORE'),('desktop','desktop','DESKTOP'),('ffxiv','addon','FFXIV-ADDON'),('wow','addon','WOW-ADDON')):
        document=a.output/('NATIVE-EXECUTOR-'+label+'-20261116-SETUP03.md')
        document.write_text('# '+label+' — install the supplied native worker, not a product\n\nFrom: Server A / QuestLog\nTo: '+label+
            '\nRequired action: configure/test this supplied runtime, then install only after owner approval.\n\nArchive: '+archive.name+'\nSHA256: '+archive_pin+
            '\nSource fingerprint: '+fingerprint+'\n\nRead START-HERE.md sections 2–5. Local role is `'+role+
            '`. Preserve the exact role identity, chat, own signing key, old journal and installed products.\n\n'+
            '1. Extract native-runtime into a new trusted directory outside the source worktree. Reuse the existing Python/dependencies.\n'+
            '2. Supply verified existing project checks, source artifact paths and only desired exact install recipes. The engine, codec, installer, verifier, recovery and scheduler installer are already implemented; do not rebuild them.\n'+
            '3. Run prepare and native preflight exactly as documented. Publish registration.proposed.json and native-sandbox-proof.json with config/receipt hashes through the direct exchange. Never publish private keys or journals.\n'+
            '4. Owner reviews this worker upgrade and exact registration. Server A operator applies register-executor using the matched proof. Stop the old role worker only after its original active work is terminal.\n'+
            '5. Run foreground disposable approve/develop/check/reject/revise/approve/install acceptance. Publish actual task/turn/execution IDs and receipts to Server A.\n'+
            '6. With owner approval, run install-launcher; publish its installation receipt. This starts only the worker runtime, never Alfador/Core/game/add-on.\n\n'+
            'Do not request that Ryven relay artifacts or implement runner source. Do not report all-worker production acceptance from the included Linux scratch or synthetic model tests.\n')
        describe(document,target,'review_only',label+': corrected runtime setup instructions — not an install approval',
            'Configure and verify the supplied actual runtime, then install its launcher only with owner approval. Existing chat, key and products are preserved.',
            'Perform numbered steps 1–6 in this role document and full START-HERE.md. Use local role '+role+'. Native configuration and sandbox proof must match the proposed registration before installation; return receipt directly to Server A.')
    print(json.dumps({'status':'actual_native_execution_packet_built','archive':str(archive),'sha256':archive_pin,
        'source_fingerprint':fingerprint,'members':len(members),'source_tests':int(match.group(1)),
        'secret_scan':'passed','live_all_worker_acceptance':False}))

if __name__=='__main__':main()
