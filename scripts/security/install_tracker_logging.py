#!/usr/bin/env python3
"""Root/operator installer; never reloads production or changes Tracker policy.

Run locally with sudo, not by sharing a password/token with an agent. All
subprocess output is kept private; status output contains no config/log values.
"""
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import socket
import stat
import subprocess
import tempfile
import time

ROOT=Path('/srv/ch-webserver')
MAIN=Path('/etc/nginx/nginx.conf')
VHOST=Path('/etc/nginx/sites-enabled/questlog.casual-heroes.com')
UNIT=Path('/etc/systemd/system/casualheroes.service')
SOCKET='/run/questlog-error-sanitizer/nginx.sock'
PACKAGE=Path('/usr/local/lib/questlog-log-sanitizer/app')
UNSET=object()


def safe_reason(exc):
    value=str(exc) if type(exc) is RuntimeError else ''
    return value if re.fullmatch(r'[a-z0-9_-]{1,120}',value) else type(exc).__name__


class InstallationFailure(RuntimeError):
    def __init__(self,phase,exc,backup):
        super().__init__('installation_failed')
        self.details={'failure_stage':phase,'reason':safe_reason(exc),'backup_directory':str(backup)}


def run(argv):
    reply=subprocess.run(argv,capture_output=True,text=True,timeout=45)
    if reply.returncode:raise RuntimeError('command_failed_'+Path(argv[0]).name)
    return reply.stdout


def command(content):
    lines=[line.split('=',1)[1] for line in content.replace('\\\n',' ').splitlines()
           if line.startswith('ExecStart=') and line!='ExecStart=']
    if len(lines)!=1:raise RuntimeError('ambiguous_service_command')
    return shlex.split(lines[0])


def effective_command(value):
    found=re.search(r'argv\[\]=(.*?)\s+;',value,re.S)
    if not found:raise RuntimeError('effective_service_command_unavailable')
    return shlex.split(found.group(1))


def validate_commands(original,current,candidate):
    expected=['--config',str(ROOT/'deploy/gunicorn_security.conf.py')]
    if candidate[1:3]!=expected or candidate.count('--config')!=1:
        raise RuntimeError('candidate_logging_argument_differs')
    without=candidate[:1]+candidate[3:]
    if original not in (without,candidate):raise RuntimeError('non_logging_service_arguments_differ')
    if current not in (original,candidate):raise RuntimeError('effective_gunicorn_arguments_differ')


def render_main(value):
    wanted='include /etc/nginx/questlog-error-logging.conf;'
    before_http=re.split(r'^\s*http\s*\{',value,maxsplit=1,flags=re.M)[0]
    if re.search(r'^\s*'+re.escape(wanted)+r'\s*$',before_http,re.M):return value
    pattern=r'^([ \t]*)error_log[ \t]+/var/log/nginx/error\.log[ \t]*;[ \t]*$'
    if len(re.findall(pattern,before_http,re.M))!=1:raise RuntimeError('unexpected_main_error_logger')
    return re.sub(pattern,lambda match:match.group(1)+wanted,value,count=1,flags=re.M)


def render_vhost(value):
    wanted='access_log /var/log/nginx/access.log questlog_no_query;'
    active='\n'.join(line for line in value.splitlines() if not line.lstrip().startswith('#'))
    existing=re.findall(r'^\s*access_log\s+([^;]+);',active,re.M)
    if existing:
        if len(existing)==2 and all(item.strip()=='/var/log/nginx/access.log questlog_no_query' for item in existing):return value
        raise RuntimeError('existing_vhost_loggers_need_review')
    pattern=r'^(server[ \t]*\{)[ \t]*$'
    if len(re.findall(pattern,value,re.M))!=2:raise RuntimeError('unexpected_vhost_layout')
    if value.count('server_name questlog.casual-heroes.com;')!=2:raise RuntimeError('unexpected_vhost_identity')
    return re.sub(pattern,lambda match:match.group(1)+'\n    '+wanted,value,flags=re.M)


def check_parent_links(path):
    if any(parent.is_symlink() for parent in path.parents):
        raise RuntimeError('managed_destination_has_symlink_parent')


def atomic_write(path,content,metadata=None,expected=UNSET):
    if expected is not UNSET:
        current=path.read_bytes() if path.exists() else None
        if path.is_symlink() or current!=expected:raise RuntimeError('concurrent_configuration_edit')
    path.parent.mkdir(parents=True,exist_ok=True,mode=0o755)
    descriptor,temp=tempfile.mkstemp(prefix='.ql-logging-',dir=path.parent)
    temp=Path(temp)
    try:
        with os.fdopen(descriptor,'wb') as handle:
            handle.write(content);handle.flush();os.fsync(handle.fileno())
        if metadata:
            shutil.copystat(metadata,temp)
            info=metadata.stat();os.chown(temp,info.st_uid,info.st_gid)
            if hasattr(os,'getxattr'):
                for key in os.listxattr(metadata):
                    if os.getxattr(metadata,key)!=os.getxattr(temp,key):raise RuntimeError('file_metadata_not_preserved')
        else:
            os.chmod(temp,0o644);os.chown(temp,0,0)
        if expected is not UNSET:
            current=path.read_bytes() if path.exists() else None
            if path.is_symlink() or current!=expected:raise RuntimeError('concurrent_configuration_edit')
        os.replace(temp,path)
    finally:
        if temp.exists():temp.unlink()  # Exact temporary file created above only.


def receiver_probe():
    nonce=secrets.token_hex(12)
    marker='ql_install_probe_'+nonce
    secret='SYNTHETIC_QUERY_'+nonce
    # systemd versions on Server A reject Python's ISO timestamp with UTC offset.
    # Epoch syntax is unambiguous and verified against the deployed journalctl.
    since='@'+str(int(time.time())-1)
    packet=f'<179>nginx: {marker} request: "GET /probe/?code={secret} HTTP/1.1"'
    with socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as sender:
        sender.settimeout(2);sender.sendto(packet.encode(),SOCKET)
    deadline=time.monotonic()+8
    while time.monotonic()<deadline:
        output=run(['/usr/bin/journalctl','-u','questlog-error-sanitizer.service','--since',since,'-n','200','-o','cat','--no-pager'])
        matched=False
        for line in output.splitlines():
            if secret in line:raise RuntimeError('receiver_probe_redaction_failed')
            try:event=json.loads(line)
            except ValueError:continue
            if marker in str(event.get('message','')):
                if (event.get('source')!='nginx' or event.get('event')!='error' or event.get('syslog_priority')!=179
                    or 'GET /probe/[REDACTED] HTTP/1.1' not in str(event.get('message',''))):
                    raise RuntimeError('receiver_probe_invalid_receipt')
                matched=True
        if matched:return
        time.sleep(.25)
    raise RuntimeError('receiver_probe_receipt_missing')


def rollback(changed,saved,content,backup):
    issues=[]
    for path in reversed(changed):
        try:
            if not path.exists() or path.read_bytes()!=content[path]:
                issues.append({'path':str(path),'reason':'concurrent_edit_preserved'});continue
            if path.is_relative_to(PACKAGE) or 'questlog-error-sanitizer.' in path.name:continue
            if path in saved:atomic_write(path,saved[path].read_bytes(),saved[path],expected=content[path])
            else:shutil.move(str(path),str(backup/('failed-'+str(changed.index(path)))))
        except Exception as exc:issues.append({'path':str(path),'reason':type(exc).__name__})
    try:run(['/usr/bin/systemctl','daemon-reload'])
    except Exception as exc:issues.append({'path':'systemd','reason':type(exc).__name__})
    return issues


def install():
    if os.geteuid()!=0:raise RuntimeError('root_required_run_with_sudo')
    if Path(__file__).resolve()!=ROOT/'scripts/security/install_tracker_logging.py':raise RuntimeError('unexpected_installer_location')
    if MAIN.is_symlink():raise RuntimeError('main_configuration_symlink_needs_review')
    if ast.parse((ROOT/'app/__init__.py').read_text()).body:raise RuntimeError('package_initializer_needs_review')
    run(['/usr/sbin/nginx','-t'])
    active_nginx=run(['/usr/sbin/nginx','-T'])
    allowed_errors={'/var/log/nginx/error.log','/dev/null error',
        'syslog:server=unix:'+SOCKET+',facility=local6,tag=questlog_nginx error'}
    if any(item.strip() not in allowed_errors for item in re.findall(r'^\s*error_log\s+([^;]+);',active_nginx,re.M)):
        raise RuntimeError('additional_nginx_error_sinks_need_review')
    original=command(UNIT.read_text())
    candidate=command((ROOT/'deploy/systemd/casualheroes-access-logging.conf').read_text())
    current=effective_command(run(['/usr/bin/systemctl','show','casualheroes','--property=ExecStart','--value']))
    validate_commands(original,current,candidate)
    environment=run(['/usr/bin/systemctl','show','casualheroes','--property=Environment','--value'])
    if 'GUNICORN_CMD_ARGS=' in environment:raise RuntimeError('gunicorn_environment_override_needs_review')
    # The existing nginx glob also loads this historical backup as configuration.
    # Preserve its routing/identity; protect its access format too. Never disable
    # or delete it as an implicit cleanup step.
    vhosts=[]
    for enabled in (VHOST,VHOST.with_name(VHOST.name+'.backup-20261024')):
        if not enabled.exists():continue
        resolved=enabled.resolve(strict=True)
        if not any(resolved.is_relative_to(parent) for parent in (Path('/etc/nginx/sites-enabled'),Path('/etc/nginx/sites-available'))):
            raise RuntimeError('unexpected_vhost_target')
        if resolved not in vhosts:vhosts.append(resolved)
    if not vhosts:raise RuntimeError('questlog_vhost_missing')
    sources={
        Path('/etc/nginx/conf.d/questlog-log-format.conf'):'deploy/alfador-tracker/nginx-http-logging.conf',
        Path('/etc/nginx/questlog-error-logging.conf'):'deploy/alfador-tracker/nginx-error-logging.conf',
        Path('/etc/systemd/system/casualheroes.service.d/90-access-logging.conf'):'deploy/systemd/casualheroes-access-logging.conf',
        Path('/etc/systemd/system/nginx.service.d/90-error-sanitizer.conf'):'deploy/systemd/nginx-error-sanitizer.conf',
        Path('/etc/systemd/system/questlog-error-sanitizer.socket'):'deploy/systemd/questlog-error-sanitizer.socket',
        Path('/etc/systemd/system/questlog-error-sanitizer.service'):'deploy/systemd/questlog-error-sanitizer.service',
        PACKAGE/'__init__.py':'app/__init__.py',PACKAGE/'security_logging.py':'app/security_logging.py',
        PACKAGE/'nginx_error_sanitizer.py':'app/nginx_error_sanitizer.py',
    }
    content={}
    for path,source in sources.items():
        source_path=ROOT/source
        if source_path.is_symlink() or not source_path.resolve().is_relative_to(ROOT):
            raise RuntimeError('source_file_outside_reviewed_tree')
        content[path]=source_path.read_bytes()
    observed={}
    for path,data in content.items():
        check_parent_links(path)
        if path.is_symlink() or (path.exists() and path.read_bytes()!=data):
            raise RuntimeError('existing_installed_candidate_differs')
        if path.exists():
            info=path.stat()
            if info.st_uid!=0 or stat.S_IMODE(info.st_mode)!=0o644:
                raise RuntimeError('existing_installed_permissions_need_review')
        observed[path]=path.read_bytes() if path.exists() else None
    observed[MAIN]=MAIN.read_bytes();content[MAIN]=render_main(observed[MAIN].decode()).encode()
    for vhost in vhosts:
        observed[vhost]=vhost.read_bytes();content[vhost]=render_vhost(observed[vhost].decode()).encode()
    config_paths=(MAIN,*vhosts)
    for path in (ROOT/'deploy/gunicorn_security.conf.py',ROOT/'app/gunicorn_logging.py'):
        run(['/usr/sbin/runuser','-u','www-data','--','/usr/bin/test','-r',str(path)])
    backup=Path(tempfile.mkdtemp(prefix='questlog-logging-',dir='/var/backups'))
    os.chmod(backup,0o700);changed=[];saved={};receipt={'backup_directory':str(backup),'installed_files':[]}
    for index,path in enumerate(content):
        if path.exists():
            if path.read_bytes()!=observed[path]:raise RuntimeError('concurrent_configuration_edit_before_backup')
            info=path.stat()
            if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode)&0o7000:
                raise RuntimeError('special_file_metadata_needs_review')
            if hasattr(os,'listxattr') and 'security.capability' in os.listxattr(path):
                raise RuntimeError('file_capabilities_need_review')
            dest=backup/f'original-{index}';shutil.copy2(path,dest)
            info=path.stat();os.chown(dest,info.st_uid,info.st_gid);saved[path]=dest
            if dest.read_bytes()!=observed[path] or stat.S_IMODE(dest.stat().st_mode)!=stat.S_IMODE(info.st_mode):
                raise RuntimeError('backup_verification_failed')
    phase='install_files'
    try:
        # Install/verify the receiver before changing nginx's selected sink.
        for path,data in content.items():
            if path in config_paths:continue
            current=path.read_bytes() if path.exists() else None
            if current!=observed[path]:raise RuntimeError('concurrent_configuration_edit')
            if current==data:continue
            atomic_write(path,data,saved.get(path),expected=observed[path]);changed.append(path)
        phase='validate_units'
        run(['/usr/bin/systemd-analyze','verify','/etc/systemd/system/questlog-error-sanitizer.service','/etc/systemd/system/questlog-error-sanitizer.socket'])
        phase='load_units'
        run(['/usr/bin/systemctl','daemon-reload'])
        phase='start_socket'
        run(['/usr/bin/systemctl','enable','--now','questlog-error-sanitizer.socket'])
        phase='start_receiver'
        run(['/usr/bin/systemctl','start','questlog-error-sanitizer.service'])
        phase='validate_socket'
        info=Path(SOCKET).stat()
        import grp
        if not stat.S_ISSOCK(info.st_mode) or stat.S_IMODE(info.st_mode)!=0o660 or info.st_uid!=0 or info.st_gid!=grp.getgrnam('www-data').gr_gid:
            raise RuntimeError('unexpected_socket_permissions')
        phase='receiver_probe'
        receiver_probe()
        phase='install_nginx_configuration'
        for path in config_paths:
            if path.read_bytes()!=observed[path]:raise RuntimeError('concurrent_configuration_edit')
            if path.read_bytes()!=content[path]:
                atomic_write(path,content[path],saved[path],expected=observed[path]);changed.append(path)
        phase='validate_nginx'
        run(['/usr/sbin/nginx','-t'])
        phase='write_receipt'
        for path in changed:
            receipt['installed_files'].append({'path':str(path),'sha256':hashlib.sha256(content[path]).hexdigest()})
        receipt.update(status='installed_not_reloaded',receiver_probe='passed',protected_vhost_files=len(vhosts),production_services_restarted=False,
                       tracker_registration_changed=False)
        (backup/'receipt.json').write_text(json.dumps(receipt,indent=2)+'\n')
        os.chmod(backup/'receipt.json',0o600)
        return receipt
    except Exception as exc:
        # Restore only our unchanged candidate files; never clobber a concurrent edit.
        issues=rollback(changed,saved,content,backup)
        # A newly started receiver can remain idle: do not stop a socket that
        # existing nginx workers might already depend on. No raw sink fallback.
        receipt.update(status='failed_no_production_reload',rollback_issues=issues,
                       receiver_may_remain_installed=True,tracker_registration_changed=False,
                       failure_stage=phase,failure_reason=safe_reason(exc))
        try:
            (backup/'receipt.json').write_text(json.dumps(receipt,indent=2)+'\n')
            os.chmod(backup/'receipt.json',0o600)
        except OSError:pass  # The final error still names the private backup.
        raise InstallationFailure(phase,exc,backup) from None


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--install',action='store_true',required=True)
    parser.parse_args()
    try:receipt=install()
    except Exception as exc:
        details=exc.details if isinstance(exc,InstallationFailure) else {'reason':safe_reason(exc)}
        print(json.dumps({'status':'failed_no_production_reload',**details,'production_services_restarted':False}),flush=True)
        return 1
    print(json.dumps(receipt,indent=2),flush=True)
    print('Installed. Owner activation commands (not executed):')
    print('sudo systemctl reload nginx')
    print('sudo systemctl restart casualheroes')
    return 0


if __name__=='__main__':raise SystemExit(main())
