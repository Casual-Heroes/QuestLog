#!/usr/bin/env python3
"""Enable only the reviewed owner public-start pilot after Core compatibility.

No scope elevation, private approval, environment edits, restart or key issuance.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT=Path('/srv/ch-webserver')


def require(value,code):
    if not value:raise RuntimeError(code)


def validate_receipt(value,contract_hash):
    require(value.get('schema')=='alfador.public-start.compatibility.v1' and value.get('status')=='passed'
        and value.get('public_start_version')=='1.0.0' and value.get('public_start_openapi_sha256')==contract_hash,
        'core_contract_compatibility_required')
    for key in ('installed_verified','initial_active_public_supported','resources_empty_enforced',
            'selected_review_preserved','legacy_pending_preserved','failed_start_not_review','mtls_public_start_probe_passed'):
        require(value.get(key) is True,'core_compatibility_check_missing')
    require(value.get('existing_grants_changed') is False and value.get('credentials_changed') is False,'core_authority_change_not_approved')
    require(isinstance(value.get('installed_release'),str) and re.fullmatch('[A-Za-z0-9_-]{1,120}',value['installed_release']),
        'invalid_core_release_identity')


def main(path,digest):
    require(os.geteuid()==0 and Path(__file__).resolve()==ROOT/'scripts/security/enable_public_research_start.py','root_fixed_path_required')
    os.chdir(ROOT);sys.path.insert(0,str(ROOT))
    try:import django
    except ImportError:os.execv(str(ROOT/'chwebsiteprj/bin/python'),[str(ROOT/'chwebsiteprj/bin/python'),'-I',str(Path(__file__).resolve()),*sys.argv[1:]])
    os.environ.setdefault('DJANGO_SETTINGS_MODULE','casualsite.settings');django.setup()
    from questlog_public_research import admission,wire,schema
    from app.alfador_ai import research_policy,research_schema,research_adapters
    from app.alfador_tracker.database import session
    from sqlalchemy import select
    spec=importlib.util.spec_from_file_location('installer',ROOT/'scripts/security/install_public_research_start.py')
    installer=importlib.util.module_from_spec(spec);spec.loader.exec_module(installer)
    module=installer.helper_module();helper=module.transport().helpers()
    receipt_path=Path(path)
    require(receipt_path.parent==Path('/home/fulldata/ServerHandoffs/inbox') and receipt_path.name.startswith('CORE-PUBLIC-START-COMPATIBILITY-')
        and receipt_path.suffix=='.json' and not receipt_path.is_symlink(),'unexpected_core_receipt_path')
    require(receipt_path.stat().st_size<=65536,'core_receipt_size')
    raw=receipt_path.read_bytes();require(hashlib.sha256(raw).hexdigest()==digest,'core_receipt_hash_mismatch')
    contract_hash=hashlib.sha256((json.dumps(wire.document(),sort_keys=True,indent=2)+'\n').encode()).hexdigest()
    receipt=json.loads(raw);validate_receipt(receipt,contract_hash)
    remote=subprocess.run(['/usr/sbin/runuser','-u','fulldata','--','/usr/bin/ssh','-p','2222','-o','BatchMode=yes',
        '-o','StrictHostKeyChecking=yes','ryven@192.168.2.154','readlink /srv/alfador-core/current'],capture_output=True,timeout=15)
    require(remote.returncode==0 and remote.stdout.decode().strip().rsplit('/',1)[-1]==receipt['installed_release'],'installed_core_release_mismatch')
    logging_check=subprocess.run(['/usr/bin/python3','-I',str(ROOT/'scripts/security/verify_tracker_logging.py'),'--verify-active'],
        capture_output=True,timeout=90)
    require(logging_check.returncode==0 and json.loads(logging_check.stdout).get('status')=='live_logging_verified','effective_logging_check_required')
    with session() as db:
        require(schema.ready(db) and admission.broker.ready(db) and research_policy.enabled(db),'research_not_ready')
        approved=json.loads(db.execute(select(research_schema.policy.c.owner_ids).where(research_schema.policy.c.id=='research')).scalar_one())
        config=admission.configuration()
        require(config['owner_ids']==approved,'owner_allowlist_review_required')
        for game in research_policy.PILOT_GAMES:research_adapters.release(db,game)
    module.secure(admission.CONFIG,helper);before=admission.CONFIG.read_bytes()
    backup=Path(tempfile.mkdtemp(prefix='questlog-public-start-enable-',dir='/var/backups'));backup.chmod(0o700)
    descriptor=os.open(backup/'policy-before.json',os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(descriptor,'wb') as output:output.write(before);output.flush();os.fsync(output.fileno())
    config['enabled']=True
    helper.atomic_write(admission.CONFIG,(json.dumps(config,indent=2)+'\n').encode(),admission.CONFIG,expected=before)
    return {'schema':'questlog.public-start-activation.v1','status':'public_start_owner_pilot_enabled',
        'owner_ids':approved,'core_release':receipt['installed_release'],'public_start_openapi_sha256':contract_hash,
        'private_browser_review_preserved':True,'legacy_grants_unchanged':True,'services_restarted':False,
        'backup_directory':str(backup),'real_user_acceptance':False}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--compatibility-receipt',required=True);parser.add_argument('--receipt-sha256',required=True);args=parser.parse_args()
    try:result=main(args.compatibility_receipt,args.receipt_sha256)
    except Exception as exc:
        reason=str(exc) if type(exc) is RuntimeError and re.fullmatch('[a-z0-9_]{1,100}',str(exc)) else 'activation_check_failed'
        print(json.dumps({'status':'public_start_activation_not_complete','reason':reason,'services_restarted':False}));raise SystemExit(1)
    print(json.dumps(result,indent=2))
