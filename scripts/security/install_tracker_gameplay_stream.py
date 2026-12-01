#!/usr/bin/env python3
"""Operator installer for the fixed Tracker sidecar. Never start/reload services.

Uses the existing logging installer's bounded atomic writes/rollback. Exact
destinations only; private backup, concurrency checks and nginx validation.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile

ROOT=Path('/srv/ch-webserver')
VHOST=Path('/etc/nginx/sites-enabled/questlog.casual-heroes.com')
SNIPPET=Path('/etc/nginx/snippets/questlog-tracker-gameplay.conf')
UNIT=Path('/etc/systemd/system/questlog-tracker-stream.service')
INCLUDE='include /etc/nginx/snippets/questlog-tracker-gameplay.conf;'


def render(value):
    # Known QuestLog layout: two top-level, unindented server blocks. Refuse
    # unknown layouts rather than attempt a general nginx parser with regex.
    starts=list(re.finditer(r'^server[ \t]*\{[ \t]*$',value,re.M))
    if len(starts)!=2:
        raise RuntimeError('unexpected_vhost_layout')
    blocks=[];end=0;changed=0
    for index,match in enumerate(starts):
        stop=starts[index+1].start() if index+1<len(starts) else len(value)
        block=value[match.start():stop]
        active='\n'.join(line for line in block.splitlines() if not line.lstrip().startswith('#'))
        if len(re.findall(r'^\s*server_name\s+questlog\.casual-heroes\.com;',active,re.M))!=1:
            raise RuntimeError('unexpected_vhost_identity')
        if re.search(r'^\s*listen\s+(?:\[::\]:)?443(?:\s|;)',active,re.M):
            if '/api/v1/alfador-tracker/gameplay/stream/' in active:
                raise RuntimeError('existing_stream_location_needs_review')
            count=active.count(INCLUDE)
            if count>1:raise RuntimeError('duplicate_stream_include')
            if not count:block=block[:match.end()-match.start()]+'\n    '+INCLUDE+block[match.end()-match.start():]
            changed+=1
        blocks.append(value[end:match.start()]+block);end=stop
    if changed!=1:raise RuntimeError('expected_one_https_vhost')
    return ''.join(blocks)


def helpers():
    path=ROOT/'scripts/security/install_tracker_logging.py'
    spec=importlib.util.spec_from_file_location('tracker_logging_install_helpers',path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


def install():
    if os.geteuid()!=0:raise RuntimeError('root_required_run_with_sudo')
    if Path(__file__).resolve()!=ROOT/'scripts/security/install_tracker_gameplay_stream.py':
        raise RuntimeError('unexpected_installer_location')
    helper=helpers()
    helper.run(['/usr/sbin/nginx','-t'])
    # Already verified production identity, recheck before installing anything.
    for unit in ('casualheroes.service','nginx.service'):
        account=helper.run(['/usr/bin/systemctl','show',unit,'--property=User','--property=Group']).splitlines()
        if unit=='casualheroes.service' and set(account)!={'User=www-data','Group=www-data'}:
            raise RuntimeError('service_identity_needs_review')
    for path in (ROOT/'.env',ROOT/'app/alfador_tracker/gameplay_stream.py',ROOT/'chwebsiteprj/bin/python'):
        helper.run(['/usr/sbin/runuser','-u','www-data','--','/usr/bin/test','-r',str(path)])
    helper.receiver_probe()
    content={UNIT:(ROOT/'deploy/alfador-tracker/gameplay-stream.service').read_bytes(),
        SNIPPET:(ROOT/'deploy/alfador-tracker/gameplay-stream.nginx.conf').read_bytes()}
    observed={}
    for path in content:
        helper.check_parent_links(path)
        if path.is_symlink():raise RuntimeError('managed_destination_symlink')
        observed[path]=path.read_bytes() if path.exists() else None
        if path.exists() and (path.stat().st_uid!=0 or stat.S_IMODE(path.stat().st_mode)!=0o644):
            raise RuntimeError('managed_permissions_need_review')
        if observed[path] not in (None,content[path]):raise RuntimeError('existing_candidate_differs')
    for entry in (VHOST,VHOST.with_name(VHOST.name+'.backup-20261024')):
        if not entry.exists():continue
        resolved=entry.resolve(strict=True)
        if not any(resolved.is_relative_to(parent) for parent in (Path('/etc/nginx/sites-enabled'),Path('/etc/nginx/sites-available'))):
            raise RuntimeError('unexpected_vhost_target')
        helper.check_parent_links(resolved)
        observed[resolved]=resolved.read_bytes();content[resolved]=render(observed[resolved].decode()).encode()
    if len(content)==2:raise RuntimeError('vhost_missing')
    backup=Path(tempfile.mkdtemp(prefix='questlog-gameplay-',dir='/var/backups'));os.chmod(backup,0o700)
    saved={};changed=[]
    for index,path in enumerate(content):
        if observed[path] is not None:
            dest=backup/('original-'+str(index));shutil.copy2(path,dest)
            if dest.read_bytes()!=observed[path]:raise RuntimeError('concurrent_edit_before_backup')
            saved[path]=dest
    try:
        for path,data in content.items():
            if data==observed[path]:continue
            helper.atomic_write(path,data,saved.get(path),expected=observed[path]);changed.append(path)
        helper.run(['/usr/sbin/nginx','-t'])
        helper.run(['/usr/bin/systemd-analyze','verify',str(UNIT)])
        receipt={'status':'installed_not_reloaded','backup_directory':str(backup),
            'installed_paths':[str(path) for path in content],'services_started_or_reloaded':False,
            'registration_changed':False,'credentials_issued':False,
            'operator_commands':['sudo systemctl daemon-reload','sudo systemctl enable --now questlog-tracker-stream.service',
                'sudo systemctl restart casualheroes','sudo systemctl reload nginx']}
        target=backup/'receipt.json';target.write_text(json.dumps(receipt,indent=2)+'\n');target.chmod(0o600)
        return receipt
    except Exception as exc:
        issues=helper.rollback(changed,saved,content,backup)
        return {'status':'failed_no_production_reload','reason':helper.safe_reason(exc),
            'backup_directory':str(backup),'rollback_issues':issues,'services_started_or_reloaded':False}


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--install',required=True,action='store_true')
    parser.parse_args()
    try:reply=install()
    except Exception as exc:
        reply={'status':'failed_no_production_reload','reason':str(exc) if type(exc) is RuntimeError and re.fullmatch('[a-z0-9_-]+',str(exc)) else type(exc).__name__}
    print(json.dumps(reply,indent=2))
    return 0 if reply['status']=='installed_not_reloaded' else 1


if __name__=='__main__':raise SystemExit(main())
