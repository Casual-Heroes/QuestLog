#!/usr/bin/env python3
"""OWNER terminal only: exact Core registration + site reload + user-worker swap.

Never invoked by a model, scheduled worker or received document. No sudoers
changes. Stops/replaces only the named Core DEVELOPMENT WORKER, not Alfador Core.
Previous runtime/unit/journals remain available for operator rollback.
"""
import argparse,hashlib,json,os,shlex,subprocess,sys
from pathlib import Path

ROOT=Path('/srv/ch-webserver')
EVIDENCE=ROOT/'runtime_data/dispatcher-operator-20261116/core-candidate08'
WORKER='da6d9b9b-cf6d-4da4-82f3-fb5b63e19472'
CONFIG='bac2eb839043ac41c7cc8bfdab86eaed4b2fcff0db2fe376fb268acf77ab62fd'
PROOF='79b4b1af389a0b7ccc920b98e5f2307f969fa0945cd62a7f78caf17d342a9c38'
REGISTRATION='eb6a5af153ef6deb4ca26f57bd864cc2172d153a33201fb243e090caa3bcdf9e'

class ActivationPending(RuntimeError):pass

def verify_logging():
    result=subprocess.run(['sudo','-n','/usr/bin/python3','-I',str(ROOT/'scripts/security/verify_tracker_logging.py'),'--verify-active'],
        capture_output=True,text=True,timeout=180)
    try:
        if len(result.stdout)>16384:raise ValueError('bounded_receipt_required')
        receipt=json.loads(result.stdout)
        if not isinstance(receipt,dict):raise ValueError('receipt_required')
    except (ValueError,TypeError):
        raise ActivationPending('logging_verifier_returned_no_valid_receipt') from None
    if result.returncode or receipt.get('status')!='live_logging_verified':
        import re
        reason=receipt.get('reason','verification_not_complete')
        # Only the verifier's bounded reason code, never stderr/raw log output.
        if not isinstance(reason,str) or not re.fullmatch(r'[A-Za-z0-9_]{1,160}',reason):reason='verification_not_complete'
        raise ActivationPending('logging_'+reason)
    print(json.dumps(receipt),flush=True)

def require_resume_registration(worker):
    if worker.get('verification_sha256')!=PROOF:
        raise RuntimeError('Candidate05 registration is not current; resume cannot replace or renew it.')

REMOTE=r'''
import hashlib,json,sqlite3,subprocess,time
from pathlib import Path
old=Path('/home/ryven/.local/lib/questlog-native-executor/core-20261116-candidate03')
runtime=Path('/home/ryven/.local/lib/questlog-native-executor/core-20261116-candidate08')
config=Path('/home/ryven/.config/questlog-native-executor/core-20261116-candidate08/config.json')
assert hashlib.sha256(config.read_bytes()).hexdigest()=='bac2eb839043ac41c7cc8bfdab86eaed4b2fcff0db2fe376fb268acf77ab62fd'
unit='questlog-native-executor-da6d9b9b-cf6d-4da4-82f3-fb5b63e19472.service'
path=Path('/home/ryven/.config/systemd/user')/unit
backup=path.with_name(unit+'.before-candidate08')
def active(database):
    if not database.exists():return False
    with sqlite3.connect(database.as_uri()+'?mode=ro',uri=True) as db:
        row=db.execute("SELECT v FROM state WHERE k='active'").fetchone()
        return bool(row and json.loads(row[0]) is not None)
assert not path.is_symlink()
if 'core-20261116-candidate08' not in path.read_text():
    assert 'core-20261116-candidate05' in path.read_text()
    assert not backup.exists(),'existing backup preserved; reconcile before retry'
    previous=Path('/home/ryven/.local/state/questlog-native-executor/core-20261116-candidate05/execution.sqlite3')
    assert not active(previous),'old execution must finish or reconcile first'
    subprocess.run(['systemctl','--user','stop',unit],check=True)
    if active(previous):
        subprocess.run(['systemctl','--user','start',unit],check=True)
        raise RuntimeError('late old task preserved; no upgrade')
    path.rename(backup)
    # If installation fails, keep BOTH configurations/evidence. Do not blindly
    # restore an older worker over a possibly started new execution.
    subprocess.run([str(old/'venv/bin/python'),'-I','-B',str(runtime/'scripts/run_questlog_executor.py'),
        'install-launcher','--config',str(config),'--sha256','bac2eb839043ac41c7cc8bfdab86eaed4b2fcff0db2fe376fb268acf77ab62fd',
        '--install','--confirm-registration-and-old-worker-stopped'],check=True)
subprocess.run(['systemctl','--user','is-active',unit],check=True)
print(json.dumps({'status':'core_candidate08_user_worker_active','previous_unit_retained':str(backup),
    'core_application_restarted':False,'product_install_recipes_added':False}))
'''

def verify_receipt_discovery():
    import requests
    with requests.Session() as transport:
        transport.trust_env=False
        response=transport.get('https://questlog.casual-heroes.com/api/v1/questlog-dispatcher/receipt-openapi/',
            timeout=(3,5),allow_redirects=False,headers={'User-Agent':'QuestLogDispatcherOperator/1.0','Accept':'application/json'})
        if response.status_code in (404,502,503,504):raise ActivationPending('signed_receipt_contract_not_live')
        if response.status_code!=200:raise ActivationPending('signed_receipt_discovery_http_'+str(response.status_code))
        value=response.json()
        version=value.get('components',{}).get('schemas',{}).get('ReceiptReply',{}).get('properties',{}).get('version',{}).get('const')
        if version!='questlog.dispatcher.receipts.v1':raise ActivationPending('signed_receipt_contract_mismatch')

def wait_for_site():
    import time,requests
    deadline=time.monotonic()+45
    while True:
        try:verify_receipt_discovery();return
        except requests.RequestException:
            reason='signed_receipt_discovery_temporarily_unavailable'
        except ActivationPending as error:
            if str(error)!='signed_receipt_contract_not_live':raise
            reason=str(error)
        if time.monotonic()>=deadline:raise ActivationPending(reason)
        time.sleep(1)

def canary_verified(task,records):
    if task.get('state')!='completed' or task.get('chat_id')!='01a1df7b-a138-7c80-8895-9404297fd20e' or not task.get('turn_id'):return False
    checks={key:'passed' for key in ('binding','artifact','terminal','result')}
    evidence=task.get('evidence') or {}
    if evidence.get('checks')!=checks or not evidence.get('artifacts'):return False
    for artifact in evidence['artifacts']:
        matching=[record for record in records if record['name']==artifact['name'] and record['sha256']==artifact['sha256']]
        if len(matching)!=1:return False
        body=matching[0]['receipt']
        if body.get('schema')!='questlog.executor.result.v1' or body.get('task_id')!=task['id'] or body.get('turn_id')!=task['turn_id'] or body.get('native_configuration_sha256')!=CONFIG or body.get('checks')!=checks:return False
    return True

def finish_live_acceptance():
    import time
    from sqlalchemy import select
    from app.alfador_tracker.database import session
    from questlog_dispatcher import state,receipts
    from questlog_handoff_reviews import store as store
    result=subprocess.run([str(ROOT/'chwebsiteprj/bin/python'),str(ROOT/'scripts/queue_core_native_review_canary.py'),
        '--apply','--case','receipt-bridge-fix'],capture_output=True,text=True,check=True,timeout=30)
    queued=json.loads(result.stdout);identity=queued['task_id']
    print(json.dumps({'status':'checking_real_canary','task_id':identity}),flush=True)
    deadline=time.monotonic()+120
    while time.monotonic()<deadline:
        with session() as db:
            task=state.latest(db,'dispatcher_task',identity)
            rows=db.execute(select(store.events.c.plan_json).where(store.events.c.review_id==identity,
                store.events.c.action==receipts.FAMILY)).all()
            records=[json.loads(row[0]) for row in rows]
        if task['state']=='completed':
            if not canary_verified(task,records):raise ActivationPending('canary_receipt_evidence_mismatch')
            break
        if task['state'] in ('failed','cancelled','blocked','pending_approval'):raise ActivationPending('canary_'+task['state'])
        time.sleep(1)
    else:raise ActivationPending('canary_completion_pending_do_not_replay')
    plan=EVIDENCE/'acceptance-plan.json'
    if hashlib.sha256(plan.read_bytes()).hexdigest()!='1bc1b351fb7dae3eef963e6c5cd5f7c08f9784a5bea1fe357fdca2b0d4f26fed':
        raise ActivationPending('acceptance_plan_changed')
    subprocess.run([str(ROOT/'chwebsiteprj/bin/python'),str(ROOT/'scripts/queue_core_fixture_install.py'),'--apply',
        '--plan',str(plan),'--sha256','1bc1b351fb7dae3eef963e6c5cd5f7c08f9784a5bea1fe357fdca2b0d4f26fed','--parent-task',identity],check=True,timeout=30)
    print(json.dumps({'status':'server_a_core_native_readonly_acceptance_passed','task_id':identity,
        'turn_id':task['turn_id'],'signed_result_bytes_received':True,'fixture_install_waits_for_separate_admin_approval':True,
        'installation_scope':'disposable acceptance directory only; no product installers','windows_workers_upgraded':False,
        'sudoers_changed':False,'real_product_install_acceptance':False}),flush=True)


def main():
    p=argparse.ArgumentParser();p.add_argument('--apply',required=True,action='store_true')
    mode=p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--confirm-site-restart',action='store_true')
    mode.add_argument('--resume-after-logging',action='store_true');a=p.parse_args()
    if not sys.stdin.isatty() or os.geteuid()==0:
        raise RuntimeError('Run as fulldata in your own terminal, not under sudo; individual steps prompt through sudo.')
    for name,pin in (('registration.json',REGISTRATION),('proof.json',PROOF)):
        path=EVIDENCE/name
        if not path.is_file() or path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest()!=pin:
            raise RuntimeError('Exact public candidate08 evidence missing or changed: '+name)
    sys.path.insert(0,str(ROOT));os.environ.setdefault('DJANGO_SETTINGS_MODULE','casualsite.settings')
    import django;django.setup()
    from app.alfador_tracker.database import session
    from questlog_dispatcher import state
    with session() as db:
        worker=state.latest(db,'dispatcher_worker',WORKER)
        expected_binding='2d9c378dd9d29e2c53a2d9c4809f9d253d56917e3531a49ba26661bd82262404' if a.resume_after_logging else '5fbbc7823c185389ad5b14df8da27b2056c28a6fbae0a1d974956fa2123df816'
        if worker['binding_digest']!=expected_binding:
            raise RuntimeError('Core binding changed; exact candidate needs review.')
        revision=worker['revision']
        if a.resume_after_logging:require_resume_registration(worker)
    # Only human authentication is unbounded. Actual operator commands are not.
    subprocess.run(['sudo','-v'],check=True)
    # The human may have slept at the password prompt. Refresh the revision and
    # binding AFTER that wait, before any privileged command; never revive a
    # disabled worker or silently accept a replaced registration.
    with session() as db:
        worker=state.latest(db,'dispatcher_worker',WORKER)
        if not worker['enabled'] or worker['binding_digest']!=expected_binding:
            raise RuntimeError('Worker disabled or replaced while waiting; fresh owner review is required.')
        if a.resume_after_logging:require_resume_registration(worker)
        revision=worker['revision']
    if not a.resume_after_logging:
        subprocess.run(['sudo','-n',str(ROOT/'chwebsiteprj/bin/python'),str(ROOT/'manage.py'),'manage_questlog_dispatcher','register-executor',
            '--registration',str(EVIDENCE/'registration.json'),'--registration-sha256',REGISTRATION,
            '--proof',str(EVIDENCE/'proof.json'),'--proof-sha256',PROOF,
            '--config-sha256',CONFIG,'--expected-revision',str(revision)],cwd=ROOT,check=True,timeout=180)
        subprocess.run(['sudo','-n','systemctl','restart','casualheroes'],check=True,timeout=120)
    wait_for_site()
    try:verify_logging()
    except subprocess.TimeoutExpired:raise ActivationPending('logging_verifier_timeout') from None
    # Check the actually running web process before touching the good worker.
    import requests
    with requests.Session() as transport:
        transport.trust_env=False
        response=transport.get('https://questlog.casual-heroes.com/api/v1/questlog-dispatcher/operator-manifest/',
            timeout=(3,12),allow_redirects=False)
        response.raise_for_status();descriptor=response.json()
        if descriptor.get('version')!='questlog.dispatcher.operator.v1' or descriptor.get('enabled') is not True or 'human_wait_timeout_seconds' not in descriptor or descriptor['human_wait_timeout_seconds'] is not None:
            raise RuntimeError('Live operator discovery did not match.')
    verify_receipt_discovery()
    subprocess.run(['ssh','-p','2222','-o','BatchMode=yes','-o','StrictHostKeyChecking=yes',
        'ryven@192.168.2.154','python3 -c '+shlex.quote(REMOTE)],check=True,timeout=180)
    finish_live_acceptance()

if __name__=='__main__':
    try:main()
    except ActivationPending as error:
        print(json.dumps({'status':'activation_paused','reason':str(error),
            'do_not_repeat_site_restart':True,
            'resume_command':'chwebsiteprj/bin/python scripts/activate_operator_wait_candidate08.py --apply --resume-after-logging'}),flush=True)
        raise SystemExit(1)
