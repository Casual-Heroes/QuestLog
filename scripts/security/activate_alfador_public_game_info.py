"""Owner-run consolidated policy-path repair, verification and owner-1 activation.

Never changes CA-directory permissions, credentials, grants, FFXIV or Core flags.
Only an operator running this command restarts the two named Server A services.
"""
import argparse
import hashlib
import http.client
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import time
from urllib.parse import quote

ROOT=Path('/srv/ch-webserver');CONFIG=Path('/etc/questlog-public-game-info.json')
OLD=Path('/etc/questlog-ai/public-game-info.json')
UNIT=Path('/etc/systemd/system/questlog-ai-public-game-info.service')
CONTRACT='fa23d58d4d93ea0ef23977ddc5302c891db51f1a8b0a3cac971c96a91640b8d2'
RECEIPT=Path('/home/fulldata/ServerHandoffs/inbox/CORE-PUBLIC-GAME-INFO-COMPATIBILITY-20261112-installed-r61-candidate01.json')
PHASE='preflight'


def require(value,reason):
    if not value:raise RuntimeError(reason)


def command(args,timeout=30):
    result=subprocess.run(args,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout,check=False)
    require(result.returncode==0,'command_failed_'+Path(args[0]).name.replace('-','_'))
    return result.stdout.decode()


def checked(path):
    for parent in (path,*path.parents):require(not parent.is_symlink(),'managed_symlink')
    info=path.stat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid==0 and not info.st_mode&0o022,'managed_permissions')
    require(info.st_size<131072,'managed_file_size')
    return path.read_bytes()


def write_policy(path,value,expected):
    if path.exists():require(checked(path)==expected,'concurrent_policy_edit')
    else:require(expected is None,'policy_disappeared')
    descriptor,name=tempfile.mkstemp(prefix='.questlog-public-info-',dir=path.parent)
    try:
        with os.fdopen(descriptor,'wb') as output:
            output.write(value);output.flush();os.fsync(output.fileno())
        os.chmod(name,0o644)
        if path.exists():require(checked(path)==expected,'concurrent_policy_edit')
        else:require(expected is None,'policy_disappeared')
        os.replace(name,path)
    finally:
        if os.path.exists(name):os.unlink(name)


def origin(path, *, status_only=False):
    connection=http.client.HTTPSConnection('questlog.casual-heroes.com',timeout=5,context=ssl.create_default_context())
    raw=socket.create_connection(('127.0.0.1',443),timeout=5)
    connection.sock=ssl.create_default_context().wrap_socket(raw,server_hostname='questlog.casual-heroes.com')
    try:
        connection.request('GET',path,headers={'Connection':'close'})
        response=connection.getresponse()
        if status_only:return response.status,b''
        body=response.read(131073)
        require(len(body)<=131072,'response_bound')
        return response.status,body
    finally:connection.close()


def await_manifest(enabled):
    deadline=time.monotonic()+30
    while time.monotonic()<deadline:
        try:
            status,raw=origin('/api/v1/alfador-ai/game-info/manifest/')
            value=json.loads(raw)
            if status==200 and value.get('enabled') is enabled:return value
        except Exception:pass
        time.sleep(0.5)
    raise RuntimeError('manifest_startup_or_policy_check_failed')


def private_dummy_probe():
    cert=Path('/var/lib/questlog-ai-public/core-server-b.crt').read_text()
    class UnixConnection(http.client.HTTPConnection):
        def connect(self):
            self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
            self.sock.settimeout(5);self.sock.connect('/run/questlog-ai-public-game-info/info.sock')
    body={'authorization':{'token':secrets.token_hex(24),'device_id':'public-info-preflight','audience':'alfador.core.ai.v1'},
        'request':{'request_key':'00000000-0000-4000-8000-000000000001','operation':'catalog_details','arguments':{'igdb_id':1}}}
    connection=UnixConnection('localhost')
    try:
        connection.request('POST','/api/v1/alfador-ai/game-info/execute/',body=json.dumps(body),headers={
            'Content-Type':'application/json','X-QuestLog-MTLS-Verify':'SUCCESS','X-QuestLog-MTLS-Cert':quote(cert,safe='')})
        response=connection.getresponse();raw=response.read(4096)
        require(response.status==401 and json.loads(raw).get('error')=='invalid_token','dummy_authorization_denial_failed')
        require(response.getheader('Cache-Control')=='private, no-store','private_cache_control_failed')
    finally:connection.close()


def main():
    global PHASE
    require(os.geteuid()==0 and Path(__file__).resolve()==ROOT/'scripts/security/activate_alfador_public_game_info.py','root_fixed_path_required')
    os.chdir(ROOT)
    source_paths=sorted((ROOT/'questlog_public_game_info').glob('*.py'))+[
        ROOT/'questlog_public_game_info/public_game_info.openapi.json',
        ROOT/'deploy/gunicorn_security.conf.py',
        ROOT/'deploy/alfador-ai/public-game-info/questlog-ai-public-game-info.service']
    def source_identity():
        require(all(p.is_file() and not p.is_symlink() for p in source_paths),'source_path_requires_review')
        return {str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in source_paths}
    source_before=source_identity()
    PHASE='core_compatibility'
    sys.path.insert(0,str(ROOT))
    compatibility=json.loads(RECEIPT.read_bytes())
    require(compatibility.get('status')=='passed' and compatibility.get('installed_verified') is True
        and compatibility.get('contract_sha256')==CONTRACT and compatibility.get('existing_grants_changed') is False
        and compatibility.get('ffxiv_enabled') is False,'core_compatibility_required')
    remote=command(['/usr/sbin/runuser','-u','fulldata','--','/usr/bin/ssh','-p','2222','-o','BatchMode=yes',
        '-o','StrictHostKeyChecking=yes','ryven@192.168.2.154','readlink /srv/alfador-core/current'],15).strip()
    require(remote.rsplit('/',1)[-1]==compatibility['installed_release'],'installed_core_release_mismatch')
    document=json.loads((ROOT/'questlog_public_game_info/public_game_info.openapi.json').read_bytes())
    require(hashlib.sha256((json.dumps(document,indent=2,sort_keys=True)+'\n').encode()).hexdigest()==CONTRACT,'contract_changed')
    # All fixtures run as the developer user; no root test execution or real accounts.
    PHASE='offline_regressions'
    for relative in ('questlog_public_game_info/test_provider_budget.py','questlog_public_game_info/tests.py',
            'scripts/security/test_install_alfador_public_game_info.py',
            'scripts/security/test_activate_alfador_public_game_info.py'):
        command(['/usr/sbin/runuser','-u','fulldata','--',str(ROOT/'chwebsiteprj/bin/python'),'-B',str(ROOT/relative)],60)
    PHASE='installed_transport'
    effective=command(['/usr/sbin/nginx','-T'])
    require('include /etc/nginx/snippets/questlog-ai-public-game-info.conf;' in effective,'new_transport_not_installed')
    snippet=checked(Path('/etc/nginx/snippets/questlog-ai-public-game-info.conf'))
    require(snippet==(ROOT/'deploy/alfador-ai/public-game-info/questlog-ai-public-game-info.nginx.conf').read_bytes(),'transport_source_mismatch')
    require(b'if ($ssl_client_verify != SUCCESS) { return 403; }' in snippet and b'proxy_pass_request_headers off;' in snippet,'mtls_header_boundary_missing')
    PHASE='policy_path_repair'
    old=checked(CONFIG) if CONFIG.exists() else checked(OLD)
    value=json.loads(old)
    require(value.get('owner_ids')==[1],'owner_allowlist_changed_review_required')
    require(value.get('refresh_enabled') is False and value.get('watchlist')==[],'refresh_policy_changed_review_required')
    backup=Path(tempfile.mkdtemp(prefix='questlog-public-info-enable-',dir='/var/backups'));backup.chmod(0o700)
    (backup/'policy-before.json').write_bytes(old);(backup/'policy-before.json').chmod(0o600)
    unit_before=checked(UNIT);(backup/'unit-before.service').write_bytes(unit_before)
    target_unit=(ROOT/'deploy/alfador-ai/public-game-info/questlog-ai-public-game-info.service').read_bytes()
    require(target_unit.replace(b' --logger-class app.gunicorn_logging.RedactingLogger',b'')==unit_before
        or target_unit==unit_before,'unit_unrelated_changes_review_required')
    value.update(enabled=False,shared_budget_verified=False,consent_purpose_approved=True)
    disabled=(json.dumps(value,indent=2)+'\n').encode()
    prior_new=checked(CONFIG) if CONFIG.exists() else None
    write_policy(CONFIG,disabled,prior_new)
    write_policy(UNIT,target_unit,unit_before)
    PHASE='owner_service_reload'
    started=int(time.time())-1
    command(['/usr/bin/systemctl','daemon-reload'])
    command(['/usr/bin/systemctl','restart','casualheroes.service','questlog-ai-public-game-info.service'],60)
    await_manifest(False)
    deadline=time.monotonic()+30
    while True:
        try:
            if origin('/',status_only=True)[0]==200:break
        except Exception:pass
        require(time.monotonic()<deadline,'website_startup_check_failed')
        time.sleep(0.5)
    pid=command(['/usr/bin/systemctl','show','casualheroes','-p','MainPID','--value']).strip()
    require(pid.isdecimal() and int(pid)>1,'web_master_unavailable')
    children=set(Path(f'/proc/{pid}/task/{pid}/children').read_text().split())
    journal=command(['/usr/bin/journalctl','-u','casualheroes','--since','@'+str(started),'--no-pager','-o','cat',
        '--grep','questlog_shared_provider_budget_ready'],10)
    markers=set(re.findall(r'questlog_shared_provider_budget_ready worker=([0-9]+)',journal))
    require(len(children)>=4 and children<=markers,'web_workers_have_not_loaded_shared_budget')
    # Correct Unix ownership must be effective for the actual service user.
    command(['/usr/sbin/runuser','-u','www-data','--',str(ROOT/'chwebsiteprj/bin/python'),'-B','-c',
        'from questlog_public_game_info.provider_budget import admission;\nwith admission(1): pass'],10)
    PHASE='effective_logging_and_denial'
    log=json.loads(command(['/usr/bin/python3','-I',str(ROOT/'scripts/security/verify_tracker_logging.py'),'--verify-active'],60))
    require(log.get('status')=='live_logging_verified','effective_logging_verification_failed')
    status,_=origin('/api/v1/alfador-ai/game-info/execute/')
    require(status==403,'public_execute_not_denied')
    private_dummy_probe()
    PHASE='owner_pilot_enable'
    require(source_before==source_identity(),'source_changed_during_verification')
    value.update(enabled=True,shared_budget_verified=True)
    enabled=(json.dumps(value,indent=2)+'\n').encode();write_policy(CONFIG,enabled,disabled)
    try:metadata=await_manifest(True)
    except Exception:
        write_policy(CONFIG,disabled,enabled)
        raise
    result={'schema':'questlog.public-game-info.activation.v1','status':'server_a_owner_pilot_enabled',
        'owner_ids':[1],'contract_sha256':CONTRACT,'core_installed_release':compatibility['installed_release'],
        'shared_provider_budget_verified':True,'web_workers_verified':len(children),'private_ca_permissions_changed':False,
        'effective_logging_verified':True,'public_execute_denied':True,'private_dummy_grant_rejected':True,
        'real_core_mtls_preflight_required_before_core_flag':True,'public_game_information_enabled':metadata['enabled'],
        'ffxiv_enabled':False,'existing_grants_changed':False,'credentials_issued':False,'refresh_enabled':False,
        'backup_directory':str(backup),'core_flag_changed':False,'real_user_acceptance':False,
        'next_server_b_command':'sudo -u alfador /srv/alfador-core/venv/bin/python -B /srv/alfador-core/current/tools/preflight_public_game_info.py'}
    result['source_files']=source_before
    receipt=backup/'activation.json';receipt.write_text(json.dumps(result,indent=2)+'\n');receipt.chmod(0o600)
    result['receipt']=str(receipt)
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--enable-owner-pilot',required=True,action='store_true');parser.parse_args()
    try:result=main()
    except Exception as exc:
        reason=str(exc) if type(exc) is RuntimeError and re.fullmatch('[a-z0-9_]{1,120}',str(exc)) else type(exc).__name__
        result={'status':'activation_not_complete','failed_step':PHASE,'reason':reason,'core_flag_changed':False,'credentials_issued':False}
    print(json.dumps(result,indent=2))
    raise SystemExit(0 if result['status']=='server_a_owner_pilot_enabled' else 1)
