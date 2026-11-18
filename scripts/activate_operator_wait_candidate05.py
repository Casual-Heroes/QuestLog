#!/usr/bin/env python3
"""OWNER terminal only: exact Core registration + site reload + user-worker swap.

Never invoked by a model, scheduled worker or received document. No sudoers
changes. Stops/replaces only the named Core DEVELOPMENT WORKER, not Alfador Core.
Previous runtime/unit/journals remain available for operator rollback.
"""
import argparse,hashlib,json,os,shlex,subprocess,sys
from pathlib import Path

ROOT=Path('/srv/ch-webserver')
EVIDENCE=ROOT/'runtime_data/dispatcher-operator-20261116/core-candidate05'
WORKER='da6d9b9b-cf6d-4da4-82f3-fb5b63e19472'
CONFIG='928f77a57acbb71ed2c3b9a9be8ae7e52682248fcd8ee8cba20c46f059891a7a'
PROOF='29de37cab62473c8909ccd677d43ce54d1590e8b947178121d0be5002f14ea9b'
REGISTRATION='202270749440daf9aafa1194dad1e0267e36a54659eb0480f0ccb3b66798962d'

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
runtime=Path('/home/ryven/.local/lib/questlog-native-executor/core-20261116-candidate05')
config=Path('/home/ryven/.config/questlog-native-executor/core-20261116-candidate05/config.json')
assert hashlib.sha256(config.read_bytes()).hexdigest()=='928f77a57acbb71ed2c3b9a9be8ae7e52682248fcd8ee8cba20c46f059891a7a'
unit='questlog-native-executor-da6d9b9b-cf6d-4da4-82f3-fb5b63e19472.service'
path=Path('/home/ryven/.config/systemd/user')/unit
backup=path.with_name(unit+'.before-candidate05')
def active(database):
    if not database.exists():return False
    with sqlite3.connect(database.as_uri()+'?mode=ro',uri=True) as db:
        row=db.execute("SELECT v FROM state WHERE k='active'").fetchone()
        return bool(row and json.loads(row[0]) is not None)
assert not path.is_symlink()
if 'core-20261116-candidate05' not in path.read_text():
    assert 'core-20261116-candidate03-checks03' in path.read_text()
    assert not backup.exists(),'existing backup preserved; reconcile before retry'
    previous=Path('/home/ryven/.local/state/questlog-native-executor/core-20261116-candidate03-checks03/execution.sqlite3')
    assert not active(previous),'old execution must finish or reconcile first'
    subprocess.run(['systemctl','--user','stop',unit],check=True)
    if active(previous):
        subprocess.run(['systemctl','--user','start',unit],check=True)
        raise RuntimeError('late old task preserved; no upgrade')
    path.rename(backup)
    # If installation fails, keep BOTH configurations/evidence. Do not blindly
    # restore an older worker over a possibly started new execution.
    subprocess.run([str(old/'venv/bin/python'),'-I','-B',str(runtime/'scripts/run_questlog_executor.py'),
        'install-launcher','--config',str(config),'--sha256','928f77a57acbb71ed2c3b9a9be8ae7e52682248fcd8ee8cba20c46f059891a7a',
        '--install','--confirm-registration-and-old-worker-stopped'],check=True)
subprocess.run(['systemctl','--user','is-active',unit],check=True)
print(json.dumps({'status':'core_candidate05_user_worker_active','previous_unit_retained':str(backup),
    'core_application_restarted':False,'product_install_recipes_added':False}))
'''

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
            raise RuntimeError('Exact public candidate05 evidence missing or changed: '+name)
    sys.path.insert(0,str(ROOT));os.environ.setdefault('DJANGO_SETTINGS_MODULE','casualsite.settings')
    import django;django.setup()
    from app.alfador_tracker.database import session
    from questlog_dispatcher import state
    with session() as db:
        worker=state.latest(db,'dispatcher_worker',WORKER)
        if worker['binding_digest']!='5fbbc7823c185389ad5b14df8da27b2056c28a6fbae0a1d974956fa2123df816':
            raise RuntimeError('Core binding changed; exact candidate needs review.')
        revision=worker['revision']
        if a.resume_after_logging:require_resume_registration(worker)
    # Only human authentication is unbounded. Actual operator commands are not.
    subprocess.run(['sudo','-v'],check=True)
    if not a.resume_after_logging:
        subprocess.run(['sudo','-n',str(ROOT/'chwebsiteprj/bin/python'),str(ROOT/'manage.py'),'manage_questlog_dispatcher','register-executor',
            '--registration',str(EVIDENCE/'registration.json'),'--registration-sha256',REGISTRATION,
            '--proof',str(EVIDENCE/'proof.json'),'--proof-sha256',PROOF,
            '--config-sha256',CONFIG,'--expected-revision',str(revision)],cwd=ROOT,check=True,timeout=180)
        subprocess.run(['sudo','-n','systemctl','restart','casualheroes'],check=True,timeout=120)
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
    subprocess.run(['ssh','-p','2222','-o','BatchMode=yes','-o','StrictHostKeyChecking=yes',
        'ryven@192.168.2.154','python3 -c '+shlex.quote(REMOTE)],check=True,timeout=180)
    print(json.dumps({'status':'server_a_and_core_operator_wait_activated',
        'windows_workers_upgraded':False,'sudoers_changed':False,'real_product_install_acceptance':False}))

if __name__=='__main__':
    try:main()
    except ActivationPending as error:
        print(json.dumps({'status':'activation_paused','reason':str(error),
            'core_worker_upgrade_attempted':False,'do_not_repeat_site_restart':True,
            'resume_command':'chwebsiteprj/bin/python scripts/activate_operator_wait_candidate05.py --apply --resume-after-logging'}),flush=True)
        raise SystemExit(1)
