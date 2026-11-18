#!/usr/bin/env python3
"""Freeze tested central source and role-specific native implementation requests."""
import argparse,ast,base64,hashlib,json,os,re,subprocess,sys,zipfile
from pathlib import Path
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','casualsite.settings')
import django;django.setup()
from jsonschema import Draft202012Validator
from questlog_dispatcher import contracts,workflow_contracts,auth
from questlog_dispatcher.test_workflow import WorkflowTests
from questlog_handoff_reviews.context import validate_descriptor
from scripts.security.check_staged_secrets import scan_lines

def encoded(value):return (json.dumps(value,sort_keys=True,indent=2)+'\n').encode()
def sha(raw):return hashlib.sha256(raw).hexdigest()

def fixtures():
    case=WorkflowTests('test_proposal_never_auto_approves_even_with_auto_development');case.setUp()
    try:
        from questlog_dispatcher import workflow as f
        candidate=case.assignment('review');operation_id=str(uuid4())
        request={'version':f.VERSION,'operation':'propose','operation_id':operation_id,
            'payload':{'candidate':candidate,'parent_task_id':None,'replaces_task_id':None}}
        reply=case.propose(candidate,operation_id=operation_id);task=reply['proposal']
        with case.db() as db:
            f.reject(db,task['id'],task['revision'],1,'Explain the required checks before implementation.')
            feedback=f.run(db,case.worker['worker_id'],'feedback',str(uuid4()),{})
            meta=f.metadata(db,task['id'])
            planned=f.run(db,case.worker['worker_id'],'plan_revision',str(uuid4()),
                {'task_id':task['id'],'expected_revision':meta['revision'],'checks':['unit_checks']})
        running=case.start();case.finish(running)
        revised={**candidate,'instructions':'Review the exact synthetic text and explain its required checks.'}
        replacement=case.propose(revised,replaces=task['id'])
        raw=json.dumps(request,sort_keys=True,separators=(',',':')).encode();nonce=str(uuid4());stamp=1000
        signed=auth.message(case.worker['worker_id'],nonce,stamp,raw)
        return {'propose-request.json':encoded(request),'pending-proposal.json':encoded(reply),
            'owner-rejection-feedback.json':encoded(feedback),'revision-planning-task.json':encoded(planned),
            'replacement-still-pending.json':encoded(replacement),
            'signature-vector.json':encoded({'synthetic_only':True,'worker_id':case.worker['worker_id'],
                'public_key':case.worker['public_key'],'request_id':nonce,'timestamp':stamp,
                'body_utf8':raw.decode(),'body_sha256':sha(raw),'message_utf8':signed.decode(),
                'signature_base64':base64.b64encode(case.private.sign(signed)).decode()}),
            'negative-cases.json':encoded({'credential_free':True,'expected_denials':[
                'foreign_worker_proposal','worker_cannot_approve','unregistered_install_recipe','stale_revision',
                'changed_artifact_or_binding','replayed_validation_is_not_authority','expired_revision_planning',
                'replaced_handoff','revision_before_planning_completed','install_without_new_approval',
                'unknown_turn_blind_retry','acknowledgement_as_execution_authority']})}
    finally:case.doCleanups()

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--mysql-receipt',type=Path,required=True);parser.add_argument('--browser-receipt',type=Path,required=True)
    parser.add_argument('--test-log',type=Path,required=True);args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    if any(args.output.iterdir()):raise ValueError('new_empty_output_required')
    mysql=json.loads(args.mysql_receipt.read_text());browser=json.loads(args.browser_receipt.read_text())
    if mysql['status']!='passed' or browser['status']!='passed':raise ValueError('test_receipts_required')
    log=args.test_log.read_text();match=re.search(r'Ran (\d+) tests',log)
    if not match or '\nOK\n' not in log:raise ValueError('passing_test_log_required')
    files=sorted(str(path.relative_to(ROOT)) for directory in ('questlog_dispatcher','questlog_handoff_reviews')
        for path in (ROOT/directory).glob('*.py'))
    files+=['app/admin_operations/templates/questlog_web/partials/handoff_reviews.html',
        'app/questlog_web/static/questlog_web/handoff-reviews.20261116-workflow01.js',
        'app/questlog_web/static/questlog_web/handoff-reviews.20261116-workflow01.css',
        'app/questlog_web/static/questlog_web/questlog-dispatcher.20261116-workflow01.js',
        'scripts/publish_alfador_handoff.py','scripts/package_handoff_context.py','scripts/collect_handoff_review_assets.py',
        'scripts/test_handoff_review_browser.py','scripts/test_handoff_review_browser.cjs',
        'scripts/verify_questlog_dispatcher_mysql.py','scripts/package_dispatcher_workflow.py',
        'deploy/handoff-sync/VALIDATION-CLOCK-V1.md','deploy/handoff-sync/APPROVED-WORKFLOW-20261116.md']
    pins={name:sha((ROOT/name).read_bytes()) for name in files};fingerprint=sha(encoded(pins))
    members={'source/'+name:(ROOT/name).read_bytes() for name in files}
    members.update({'contracts/dispatcher.openapi.json':encoded(contracts.openapi()),
        'contracts/workflow.openapi.json':encoded(workflow_contracts.openapi()),
        'START-HERE.md':(ROOT/'deploy/handoff-sync/APPROVED-WORKFLOW-20261116.md').read_bytes(),
        'receipts/mysql.json':encoded(mysql),'receipts/browser.json':encoded(browser),
        'receipts/source-tests.txt':args.test_log.read_bytes()})
    for name,raw in fixtures().items():members['fixtures/'+name]=raw
    contract=workflow_contracts.openapi()
    for name in ('WorkflowRequest','WorkflowReply'):
        Draft202012Validator.check_schema({'$ref':'#/components/schemas/'+name,'components':contract['components']})
    for name in ('pending-proposal.json','owner-rejection-feedback.json','revision-planning-task.json','replacement-still-pending.json'):
        Draft202012Validator({'$ref':'#/components/schemas/WorkflowReply','components':contract['components']}).validate(json.loads(members['fixtures/'+name]))
    receipt={'schema':'questlog.approved-workflow.source-readiness.v1','status':'central_source_verified_native_rollout_pending',
        'git_head_context':subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
        'dirty_source_fingerprint':fingerprint,'source_sha256':pins,'unit_tests_passed':int(match.group(1)),
        'innodb_verified':True,'synthetic_browser_verified':True,'native_all_worker_acceptance':False,
        'services_restarted':False,'worker_registration_or_keys_changed':False,'production_tasks_created':False,
        'commit_or_push_performed':False,'remaining_dependencies':[
            'matched native workflow adapter and no-tool revision-planning receipt on each worker',
            'OS-enforced development sandbox and independent tests/artifact verification',
            'separately reviewed action-specific local installation recipes and runner upgrade',
            'Core own supervisor halt reconciliation; Windows current contact; WoW exact registration/compatibility',
            'owner-controlled promotion and full per-device approve/reject/revise/install acceptance']}
    members['SOURCE-READINESS.json']=encoded(receipt)
    for name,raw in members.items():
        text=raw.decode('utf-8')
        if scan_lines((name,n,line) for n,line in enumerate(text.splitlines(),1)):raise ValueError('secret_scan_rejected:'+name)
        if name.endswith('.py'):ast.parse(text,filename=name)
    manifest={name:sha(raw) for name,raw in members.items()}
    members['MANIFEST.sha256']=''.join(pin+'  '+name+'\n' for name,pin in sorted(manifest.items())).encode()
    archive=args.output/'questlog-approved-workflow-20261116-candidate01.zip'
    with zipfile.ZipFile(archive,'x',compression=zipfile.ZIP_DEFLATED) as z:
        for name,raw in members.items():z.writestr(name,raw)
    with zipfile.ZipFile(archive) as z:
        assert all(sha(z.read(name))==pin for name,pin in manifest.items())
    archive_sha=sha(archive.read_bytes())
    archive.with_name(archive.name+'.sha256').write_text(archive_sha+'  '+archive.name+'\n')
    recipients=['server-b-core','windows-desktop','ffxiv-addon','wow-addon']
    def description(path,target,action,title,summary,location,commands):
        value={'schema':'questlog.handoff-review-description.v1','artifact_sha256':sha(path.read_bytes()),
            'handoff_id':('workflow-'+path.stem)[:100],'title':title,'summary':summary,
            'publisher':'Server A / QuestLog','recipients':recipients,'kind':'action_request',
            'requested_action':action,'target':target,'install_location':location,
            'changes':['Explicit approval -> durable queue; rejection feedback -> bounded planning -> new pending request.',
                'Separate action-specific install/activation/restart/rollback authority; preserve all existing histories.',
                'Implement and test matched native adapter/executor source; do not install this packet on peers.'],
            'prerequisites':['Read START-HERE.md, verify the ZIP/member hashes and exact source identity.',
                'Native sandbox and independent verifier are required before development execution.',
                'No generic install recipe, private journal/key export, new chat or scope elevation.'],
            'restart_impact':'None authorized by this source implementation request. Native upgrade and production restart need separate owner approval.',
            'rollback':'No native runtime changed by receipt. Preserve source/queues. For a later rollout, use the exact reviewed prior backup and disable new claims; never erase uncertain tasks or restore old approval authority.',
            'reported_status':'source_tested_not_installed_on_native_workers','related':[],
            'proposed_command':commands}
        validate_descriptor(value,value['artifact_sha256'])
        path.with_name(path.name+'.review.json').write_bytes(encoded(value))
    description(archive,'server_a','review_only','Review tested central approval/revision candidate — native rollout still required',
        'Central source, schemas, fixtures, InnoDB and browser results. Review the exact candidate; do not interpret this ZIP as an installed all-worker execution harness.',
        '/srv/ch-webserver','Review START-HERE.md and SOURCE-READINESS.json. Verify all manifests/tests and complete the named native dependencies before the owner performs a website restart. Do not apply this source snapshot over another device checkout.')
    targets=[('server_b','SERVER-B-CORE','/home/ryven/alfador-migration/dispatcher-core-worktree'),
        ('desktop','WINDOWS-DESKTOP',r'G:\OneDrive\MeldTools\.worktrees\alfador-desktop-dispatcher'),
        ('addon','FFXIV-ADDON',r'G:\OneDrive\MeldTools\.worktrees\alfador-ffxiv-dispatcher-20261115'),
        ('addon','WOW-ADDON',r'G:\Projects\Alfador-WoW\.worktrees\wow-dispatcher-20261115\Forever; adjacent isolated Retail')]
    for target,label,location in targets:
        path=args.output/(label+'-APPROVED-WORKFLOW-20261116-IMPLEMENT01.md')
        text=f'''# {label}: implement the matched approved-workflow runner\n\nFrom: Server A / QuestLog\nFor: {label} developer, not a product installer\nRequired action: IMPLEMENT AND TEST SOURCE; no installation, activation or restart.\n\nUse {archive.name}, SHA256 {archive_sha}. Central source fingerprint {fingerprint}.\nRead its START-HERE.md for exact worker identities, operation sequence, boundaries, setup/rollback and acceptance.\n\n1. Preserve the current chat, dirty files, private key/journal, installed products and existing scheduler.\n2. Implement the exact separate workflow codec and durable feedback/planning/proposal handling. No static receipt grants authority.\n3. Implement the OS-enforced source/test/package harness and independent named-test/artifact verifier. Prove denied private-state/game/production access.\n4. Implement only reviewed local action-specific deployment procedures; no generic shell or model-accessible deployment key. No production restart capability without separate approval.\n5. Keep the existing read-only runner unchanged until this candidate is reviewed and separately installed. Core: inspect/reconcile its own current halt. WoW: finish exact registration and current clock-budget compatibility; preserve editions.\n6. Return one hash-pinned native source candidate with tests, supported actions, public registration/recipe proposal, exact install/verify/rollback commands, and a separate upgrade approval request through the existing exchange. Do not ask Ryven to relay it.\n\nSuccessful receipt of this request is NOT installation or all-worker live acceptance. Report precise remaining blockers with an owner and diagnostic receipt.\n'''
        path.write_text(text)
        description(path,target,'implement',label+': implement the approved-workflow adapter and execution harness',
            'Source implementation requested, not FYI and not an installation. Return the tested native candidate plus a separate owner-reviewed upgrade request. Preserve the running read-only worker and existing chats.',
            location,'Perform the six numbered source implementation steps in this document and the ZIP START-HERE.md. Run native sandbox, lease/revocation, independent verification, sequential queue, rejection/revision and install-proposal tests; publish the candidate and exact upgrade instructions to Server A. Do not install, activate or restart anything on receipt.')
    print(json.dumps({'status':'source_packet_built_not_installed','archive':str(archive),'sha256':archive_sha,
        'source_fingerprint':fingerprint,'members':len(members),'source_tests':int(match.group(1)),
        'secret_scan':'passed','native_all_worker_acceptance':False}))

if __name__=='__main__':main()
