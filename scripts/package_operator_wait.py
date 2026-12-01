#!/usr/bin/env python3
"""Immutable complete native/runtime candidate with honest acceptance boundaries."""
import argparse,ast,hashlib,json,os,re,subprocess,sys,zipfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','casualsite.settings')
import django;django.setup()
from questlog_dispatcher import contracts,workflow_contracts,operator_contracts,receipt_contracts
from questlog_handoff_reviews.context import validate_descriptor
from scripts.security.check_staged_secrets import scan_lines

def raw(value):return (json.dumps(value,sort_keys=True,indent=2)+'\n').encode()
def sha(data):return hashlib.sha256(data).hexdigest()

def main():
    p=argparse.ArgumentParser();p.add_argument('--output',required=True,type=Path)
    p.add_argument('--candidate',default='candidate11',choices=('candidate11',))
    for name in ('tests','mysql','browser'):p.add_argument('--'+name,required=True,type=Path)
    a=p.parse_args();a.output.mkdir(parents=True,exist_ok=True)
    if any(a.output.iterdir()):raise ValueError('new_empty_output_required')
    log=a.tests.read_text();count=re.search(r'Ran (\d+) tests',log)
    if not count or '\nOK\n' not in log:raise ValueError('passing_tests_required')
    receipts={name:json.loads(getattr(a,name).read_text()) for name in ('mysql','browser')}
    if any(item.get('status')!='passed' for item in receipts.values()):raise ValueError('passing_receipts_required')
    paths=[path for directory in ('questlog_executor','questlog_dispatcher','questlog_handoff_reviews')
           for path in sorted((ROOT/directory).glob('*.py'))]
    paths += [ROOT/name for name in ('scripts/run_questlog_executor.py','scripts/supervise_questlog_executor.py',
        'scripts/test_executor_native_probe.py','scripts/package_operator_wait.py','scripts/verify_questlog_dispatcher_mysql.py',
        'scripts/activate_operator_wait_candidate05.py',
        'scripts/prepare_windows_native_workers.py',
        'scripts/queue_core_native_review_canary.py',
        'scripts/queue_core_fixture_install.py',
        'scripts/collect_handoff_review_assets.py','scripts/test_handoff_review_browser.py','scripts/test_handoff_review_browser.cjs',
        'app/management/commands/manage_questlog_dispatcher.py',
        'app/admin_operations/templates/questlog_web/partials/handoff_reviews.html',
        'app/questlog_web/static/questlog_web/handoff-reviews.20261116-simple03.js',
        'app/questlog_web/static/questlog_web/handoff-reviews.20261116-workflow01.css',
        'app/questlog_web/static/questlog_web/questlog-dispatcher.20261116-receipt03.js',
        'deploy/handoff-sync/OPERATOR-WAIT-20261116.md')]
    if a.tests.stat().st_mtime < max(path.stat().st_mtime for path in paths):
        raise ValueError('source_changed_after_test_receipt_rerun_tests')
    members={'source/'+str(path.relative_to(ROOT)):path.read_bytes() for path in paths}
    for path in sorted((ROOT/'questlog_executor').glob('*.py')):
        if path.name=='tests.py' or path.name.startswith('test_'):continue
        members['native-runtime/questlog_executor/'+path.name]=path.read_bytes()
    for name in ('run_questlog_executor.py','supervise_questlog_executor.py','test_executor_native_probe.py'):
        members['native-runtime/scripts/'+name]=(ROOT/'scripts'/name).read_bytes()
    for name,value in {'dispatcher':contracts.openapi(),'workflow':workflow_contracts.openapi(),'operator':operator_contracts.openapi(),'receipt':receipt_contracts.openapi()}.items():
        members['contracts/'+name+'.openapi.json']=raw(value)
        members['native-runtime/contracts/'+name+'.openapi.json']=raw(value)
    members['native-runtime/requirements.txt']=b'cryptography>=41\njsonschema>=4.18\n'
    members['START-HERE.md']=(ROOT/'deploy/handoff-sync/OPERATOR-WAIT-20261116.md').read_bytes().replace(b'candidate04',a.candidate.encode())
    members['START-HERE.md']=(b'# Candidate11 idle-timeout and pinned-input upgrade corrections\n\n'
        b'Supersedes the staged, unregistered candidate10 without changing worker identity, permissions, recipes, contracts or product-install authority. Candidate08 completed and delivered its signed read-only canary, then its supervisor halted while idle because a direct Python TimeoutError from the HTTPS poll was not normalized to the existing transient offline-reconciliation path. No command or product installation was active or unknown.\n\n'
        b'Candidate11 maps direct HTTPS TimeoutError to dispatcher_offline_reconcile, carries missing hash-pinned role check inputs into a new runtime before recomputing their hashes, and refuses to restore old executor, script or contract code. Candidate10 Core staging exposed the remaining copy-before-hash ordering defect before configuration, registration or launch.\n\n'
        b'The Server A receipt handler and Admin assets are already live from candidate08; this worker-only successor does not require a QuestLog, nginx, Alfador Core or product restart. Apply a new exact local proof, registration revision and launcher transition. Do not edit or restart the failed candidate08 runtime in place.\n\n'+members['START-HERE.md'])
    members['receipts/tests.txt']=log.encode()
    for name,value in receipts.items():members['receipts/'+name+'.json']=raw(value)
    source_pins={str(path.relative_to(ROOT)):sha(path.read_bytes()) for path in paths}
    status={'schema':'questlog.operator-wait.source-state.v1','status':'source_and_disposable_acceptance_passed',
        'source_fingerprint':sha(raw(source_pins)),'source_sha256':source_pins,
        'git_head_context':subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip(),
        'tests_passed':int(count.group(1)),'human_wait_timeout_seconds':None,
        'innodb_wait_resume_revoke_verified':True,'chromium_wait_resume_verified':True,
        'real_user_level_fixture_pause_install_verify_cycle':True,'actual_sudo_execution_verified':False,
        'root_helper_real_child_cancellation_test':'unprivileged_disposable_subprocess_with_mocked_root_path_checks',
        'server_a_production_reloaded':False,'native_workers_upgraded_to_this_candidate':False,
        'all_worker_live_acceptance':False,'credentials_or_permissions_changed':False,'commit_or_push':False,
        'known_core_predecessor':'candidate08 registered; signed read-only canary completed; idle worker later halted on an unnormalized HTTPS TimeoutError with no active command; candidate10 staged but config preparation stopped before configuration, registration or launch because a remapped pinned input was hashed before being copied',
        'workers':{'core':{'worker_id':'da6d9b9b-cf6d-4da4-82f3-fb5b63e19472','thread':'01a1df7b-a138-7c80-8895-9404297fd20e'},
            'desktop':{'worker_id':'dc35a511-4fd2-44a8-bc44-982e1ac947ff','thread':'01a1df7a-c9ff-7693-b89d-e899b151c864'},
            'ffxiv':{'worker_id':'eae780be-d69d-49b8-91da-9d23d1a33e28','thread':'01a1df7e-1698-7702-a00a-2af8551bb24d'},
            'wow':{'worker_id':'520cc8a3-2977-42c7-a9fe-0b65c044bc9d','thread':'01a1e073-b59f-72c0-87d1-992b926edf91'}}}
    members['SOURCE-STATE.json']=raw(status)
    members['SUPERSEDES.json']=raw({'schema':'questlog.operator-wait.supersession.v1',
        'superseded_artifact_sha256':'c5ca460cb123bd9892268c8eb421818c5384f24b5cbe39f21a8502c50604aef1',
        'reason':'Preserve candidate10 corrections while materializing legitimate role inputs before recomputing remapped pins, without restoring old trusted runtime code.',
        'existing_permissions_unchanged':True,'failed_canary_reexecuted':False})
    for name,data in members.items():
        text=data.decode()
        if scan_lines((name,i,line) for i,line in enumerate(text.splitlines(),1)):raise ValueError('secret_scan_failed:'+name)
        if name.endswith('.py'):ast.parse(text,filename=name)
    manifest={name:sha(data) for name,data in members.items()}
    members['MANIFEST.sha256']=''.join(pin+'  '+name+'\n' for name,pin in sorted(manifest.items())).encode()
    target=a.output/('questlog-native-operator-wait-20261116-'+a.candidate+'.zip')
    with zipfile.ZipFile(target,'x',compression=zipfile.ZIP_DEFLATED) as archive:
        for name,data in members.items():archive.writestr(name,data)
    with zipfile.ZipFile(target) as archive:
        if any(sha(archive.read(name))!=pin for name,pin in manifest.items()):raise ValueError('archive_integrity_failed')
    target.with_name(target.name+'.sha256').write_text(sha(target.read_bytes())+'  '+target.name+'\n')
    recipients=['server-b-core','windows-desktop','ffxiv-addon','wow-addon']
    def describe(path,title,summary,target_role,command):
        value={'schema':'questlog.handoff-review-description.v1','artifact_sha256':sha(path.read_bytes()),
            'handoff_id':path.stem[:100],'title':title,'summary':summary,'publisher':'Server A / QuestLog',
            'recipients':recipients,'kind':'documentation','requested_action':'review_only','target':target_role,
            'install_location':'Exact existing native role runtime; stage '+a.candidate+' separately. See START-HERE.md.',
            'changes':['Unlimited durable human wait, Admin resume, exact live validation and protected Linux operator helper.',
                       'Existing runtime engine, installer, verifier, rollback and queue retained. No automatic sudo or UAC.'],
            'prerequisites':['Verify manifest and SOURCE-STATE.json; preserve identity and local journals.',
                             'Run actual per-device native proof and return exact local upgrade request before installation.'],
            'restart_impact':'Review starts nothing. Website production reload remains owner-only; local worker upgrade needs its exact approval.',
            'rollback':'Keep previous runtime and launcher; never erase pending or uncertain execution evidence.',
            'reported_status':'source_tested_native_upgrade_required','related':[],'proposed_command':command}
        validate_descriptor(value,value['artifact_sha256'])
        path.with_name(path.name+'.review.json').write_bytes(raw(value))
    describe(target,'Native operator waits — complete '+a.candidate+' source and runtime',
        'Read the exact installation and ownership instructions. This snapshot does not claim remote installation or authorize a product deployment.',
        'server_a','Review START-HERE.md and SOURCE-STATE.json. Server A stages reviewed source and owner reload; each team prepares its exact native upgrade and returns acceptance.')
    for role,team in (('CORE','server_b'),('DESKTOP','desktop'),('FFXIV-ADDON','addon'),('WOW-ADDON','addon')):
        doc=a.output/('OPERATOR-WAIT-'+role+'-20261116-SETUP10.md')
        doc.write_text('# '+role+' — '+a.candidate+' native wait upgrade\n\nFrom: Server A / QuestLog\nFor: '+role+'\n\n'
            'Action: read the complete START-HERE.md in '+target.name+'. Prepare the exact local runtime/configuration upgrade, native proof and installation request. '
            'Do not replace a running chat or product. This document is not installation approval.\n\n'
            'Use your existing signer and shared exchange; send configuration/proof public hashes and exact launcher transition to Server A. '
            'Do not ask the owner to relay files, choose a worker or fill developer checks. '
            'If a native test fails, fix the local test/setup and return evidence. Never call Linux/synthetic success Windows acceptance.\n\n'
            'The complete packet supplies the runner; implement no replacement transport. Operator waits persist indefinitely, '
            'but root commands remain bounded and need an explicitly registered protected procedure. See full setup and rollback inside the archive.\n')
        describe(doc,role+' — exact native operator-wait setup instructions',
            'Prepare the local matched upgrade and complete owner-reviewable installation request. No installation or production restart is approved by reading this document.',
            team,'Read START-HERE.md from the '+a.candidate+' archive, follow the named role binding, run native preflight and publish the exact proposed upgrade through the shared exchange.')
    print(json.dumps({'status':'candidate_packaged','path':str(target),'sha256':sha(target.read_bytes()),
        'source_fingerprint':status['source_fingerprint'],'tests_passed':status['tests_passed'],'members':len(members),
        'all_worker_live_acceptance':False,'secret_scan':'passed'}))

if __name__=='__main__':main()
