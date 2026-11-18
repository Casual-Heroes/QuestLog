#!/usr/bin/env python3
"""Fixed additive public-start transport/schema install. No restart or activation."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

ROOT=Path('/srv/ch-webserver')
SNIPPET=Path('/etc/nginx/snippets/questlog-alfador-ai-research.conf')
DROPIN=Path('/etc/systemd/system/questlog-ai-research-control.service.d/95-public-start.conf')
CONFIG=Path('/etc/questlog-public-research.json')
PRUNE=Path('/etc/systemd/system/questlog-ai-public-research-prune.service')
TIMER=Path('/etc/systemd/system/questlog-ai-public-research-prune.timer')
ALLOWED={SNIPPET,DROPIN,CONFIG,PRUNE,TIMER}
SCHEMA='questlog.public-start-install.v1'


def helper_module():
    spec=importlib.util.spec_from_file_location('public_info_transport',ROOT/'scripts/security/install_alfador_public_game_info.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


def transport_bytes(base):
    blocks=re.findall(r'location = /api/v1/alfador-ai/research/session-request/ \{.*?^\}',base.decode(),re.M|re.S)
    if len(blocks)!=1:raise RuntimeError('unexpected_research_transport')
    template=blocks[0]
    for required in ('if ($ssl_client_verify != SUCCESS) { return 403; }','proxy_pass_request_headers off;',
            'http://unix:/run/questlog-ai-research-control/control.sock;','include /etc/nginx/questlog-error-logging.conf;'):
        if required not in template:raise RuntimeError('research_transport_boundary_missing')
    return b'\n\n'+b'\n\n'.join(template.replace('/session-request/','/'+name+'/').replace('proxy_read_timeout 24s;','proxy_read_timeout 9s;').encode()
        for name in ('public-start','public-manifest','public-openapi'))+b'\n'


def candidates(base,owners):
    dropin=('[Service]\nExecStart=\nExecStart=/srv/ch-webserver/chwebsiteprj/bin/gunicorn '
        '--config /srv/ch-webserver/deploy/alfador-ai/research-control.gunicorn.py '
        'questlog_public_research.wsgi:control_application\n').encode()
    prune=b'''[Unit]
Description=QuestLog public research idempotency receipt retention
After=network.target
[Service]
Type=oneshot
User=www-data
Group=www-data
WorkingDirectory=/srv/ch-webserver
Environment=PYTHONDONTWRITEBYTECODE=1
ExecStart=/srv/ch-webserver/chwebsiteprj/bin/python -B -m questlog_public_research.cleanup
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6
ReadWritePaths=/srv/ch-webserver/cache /srv/ch-webserver/logs
'''
    timer=b'''[Unit]
Description=Bounded QuestLog public research receipt cleanup
[Timer]
OnBootSec=2min
OnUnitActiveSec=60s
Unit=questlog-ai-public-research-prune.service
[Install]
WantedBy=timers.target
'''
    return {SNIPPET:base+transport_bytes(base),DROPIN:dropin,CONFIG:(json.dumps({'enabled':False,'owner_ids':owners},indent=2)+'\n').encode(),
        PRUNE:prune,TIMER:timer}


def require_root():
    if os.geteuid()!=0 or Path(__file__).resolve()!=ROOT/'scripts/security/install_public_research_start.py':raise RuntimeError('root_fixed_path_required')


def install():
    require_root();os.chdir(ROOT);sys.path.insert(0,str(ROOT))
    try:import django
    except ImportError:os.execv(str(ROOT/'chwebsiteprj/bin/python'),[str(ROOT/'chwebsiteprj/bin/python'),'-I',str(Path(__file__).resolve()),*sys.argv[1:]])
    os.environ.setdefault('DJANGO_SETTINGS_MODULE','casualsite.settings');django.setup()
    from sqlalchemy import select
    from app.alfador_tracker.database import engine,session
    from app.alfador_tracker.operations import backup_database
    from app.alfador_ai import research_schema
    from questlog_public_research import schema
    module=helper_module();helper=module.transport().helpers()
    helper.run(['/usr/sbin/nginx','-t'])
    module.transport().validate_pki(helper)
    helper.receiver_probe()
    with session() as db:
        owners=json.loads(db.execute(select(research_schema.policy.c.owner_ids).where(research_schema.policy.c.id=='research')).scalar_one())
        existed=__import__('sqlalchemy').inspect(db.connection()).has_table(schema.starts.name)
        if existed and not schema.ready(db):raise RuntimeError('public_start_schema_differs_no_alter')
    if not owners or any(type(owner) is not int or owner<=0 for owner in owners):raise RuntimeError('research_owner_allowlist_invalid')
    base=(ROOT/'deploy/alfador-ai/research.nginx.conf').read_bytes();planned=candidates(base,owners)
    states={path:module.snapshot(path,helper) for path in planned}
    observed={path:path.read_bytes() if states[path] else None for path in planned}
    if observed[SNIPPET] not in (base,planned[SNIPPET]):raise RuntimeError('unreviewed_nginx_research_changes')
    for path in (DROPIN,PRUNE,TIMER):
        if observed[path] not in (None,planned[path]):raise RuntimeError('existing_managed_file_differs')
    if observed[CONFIG] is not None:
        from questlog_public_research.admission import configuration
        current=configuration()
        if current['owner_ids']!=owners:raise RuntimeError('public_owner_allowlist_review_required')
        if current['enabled']:raise RuntimeError('public_start_already_enabled_install_requires_review')
        planned[CONFIG]=observed[CONFIG]
    backup=Path(tempfile.mkdtemp(prefix='questlog-public-research-',dir='/var/backups'));backup.chmod(0o700)
    receipt={'schema':SCHEMA,'status':'prepared','backup_directory':str(backup),'files':[],
        'schema_preexisting':existed,'owner_ids':owners,'services_started_or_reloaded':False,'registration_changed':False}
    module.write_receipt(backup,receipt)
    database_backup=backup_database() if not existed else None
    if not existed:schema.metadata.create_all(engine())
    with session() as db:
        if not schema.ready(db):raise RuntimeError('public_start_schema_verification_failed')
    receipt['database_backup_directory']=str(database_backup) if database_backup else None
    try:
        for index,(path,content) in enumerate(planned.items()):
            if module.snapshot(path,helper)!=states[path]:raise RuntimeError('concurrent_configuration_edit')
            if observed[path]==content:continue
            saved=None
            if observed[path] is not None:
                saved=backup/('original-'+str(index));shutil.copy2(path,saved)
                os.chown(saved,0,0)
            helper.atomic_write(path,content,saved,expected=observed[path])
            receipt['files'].append({'path':str(path),'installed_state':module.snapshot(path,helper),
                'backup':saved.name if saved else None,'backup_state':module.snapshot(saved,helper) if saved else None})
            module.write_receipt(backup,receipt)
        helper.run(['/usr/sbin/nginx','-t'])
        helper.run(['/usr/bin/systemd-analyze','verify',str(PRUNE),str(TIMER)])
        receipt['status']='installed_not_reloaded';digest=module.write_receipt(backup,receipt)
    except Exception:
        try:module.restore(helper,backup,receipt);receipt['rollback_status']='restored_not_reloaded'
        except Exception:receipt['rollback_status']='review_backup_required'
        receipt['status']='installation_failed_no_reload';module.write_receipt(backup,receipt)
        raise RuntimeError('installation_failed_review_private_backup') from None
    return {'status':receipt['status'],'receipt':str(backup/'receipt.json'),'receipt_sha256':digest,
        'schema_installed':True,'public_start_enabled':False,'services_started_or_reloaded':False,
        'owner_commands':['sudo systemctl daemon-reload','sudo systemctl restart questlog-ai-research-control',
            'sudo systemctl enable --now questlog-ai-public-research-prune.timer','sudo systemctl reload nginx'],
        'activation_requires_core_compatibility':True,'legacy_research_registration_changed':False}


def rollback(path,digest):
    require_root();module=helper_module();helper=module.transport().helpers()
    receipt_path=Path(path);backup=receipt_path.parent
    if (receipt_path.name!='receipt.json' or backup.parent!=Path('/var/backups')
            or not re.fullmatch('questlog-public-research-[a-z0-9_]+',backup.name)):raise RuntimeError('invalid_rollback_path')
    module.secure(backup,helper,private=True,directory=True);module.secure(receipt_path,helper,private=True)
    raw=receipt_path.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=digest:raise RuntimeError('receipt_hash_mismatch')
    receipt=json.loads(raw)
    if receipt.get('schema')!=SCHEMA or receipt.get('status')!='installed_not_reloaded':raise RuntimeError('invalid_rollback_receipt')
    seen=set()
    for entry in receipt['files']:
        if Path(entry['path']) not in ALLOWED or entry['path'] in seen:raise RuntimeError('invalid_rollback_target')
        seen.add(entry['path'])
        if entry['backup'] is not None and not re.fullmatch('original-[0-9]+',entry['backup']):raise RuntimeError('invalid_backup_name')
    # Disable the narrowly scoped new gate; preserve its file and owner list.
    # Activation legitimately changes this one flag after installation.
    module.secure(CONFIG,helper)
    config_raw=CONFIG.read_bytes();config=json.loads(config_raw)
    if set(config)!={'enabled','owner_ids'} or config['owner_ids']!=receipt['owner_ids'] or type(config['enabled']) is not bool:
        raise RuntimeError('concurrent_public_policy_edit_preserved')
    config['enabled']=False
    helper.atomic_write(CONFIG,(json.dumps(config,indent=2)+'\n').encode(),CONFIG,expected=config_raw)
    module.restore(helper,backup,{**receipt,'files':[entry for entry in receipt['files'] if Path(entry['path'])!=CONFIG]})
    receipt['status']='rolled_back_not_reloaded';digest=module.write_receipt(backup,receipt)
    return {'status':receipt['status'],'receipt_sha256':digest,'schema_and_history_preserved':True,
        'public_start_disabled':True,'policy_file_preserved':True,'services_restarted':False}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--install',action='store_true');group.add_argument('--rollback');parser.add_argument('--receipt-sha256')
    args=parser.parse_args()
    try:result=install() if args.install else rollback(args.rollback,args.receipt_sha256)
    except Exception as exc:
        reason=str(exc) if type(exc) is RuntimeError and re.fullmatch('[a-z0-9_]{1,100}',str(exc)) else 'operator_check_failed'
        print(json.dumps({'status':'public_start_install_not_complete','reason':reason,'services_restarted':False}));raise SystemExit(1)
    print(json.dumps(result,indent=2))
