#!/usr/bin/env python3
"""Root-only fixed-path public-information transport install/receipt rollback.

Never reloads, starts, enables, installs database schema, or changes registration.
Only the two units, refresh timer, disabled configuration, snippet and reviewed
origin vhost include are managed. Source is installed separately. No activation.
Receipts/backups remain private. Run in an operator maintenance window: expected
content/metadata checks are optimistic safeguards, not locks on other editors.
Multi-file changes are not crash-atomic; interruption or partial rollback needs
operator review of the private backups rather than an unconditional retry.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import pwd

ROOT = Path('/srv/ch-webserver')
UNIT = Path('/etc/systemd/system/questlog-ai-public-game-info.service')
CONTROL = Path('/etc/systemd/system/questlog-ai-public-game-refresh.service')
TIMER = Path('/etc/systemd/system/questlog-ai-public-game-refresh.timer')
CONFIG = Path('/etc/questlog-public-game-info.json')
SNIPPET = Path('/etc/nginx/snippets/questlog-ai-public-game-info.conf')
INCLUDE = 'include /etc/nginx/snippets/questlog-ai-public-game-info.conf;'
VHOST = Path('/etc/nginx/sites-enabled/questlog.casual-heroes.com')
VHOST_BASES = (Path('/etc/nginx/sites-enabled'), Path('/etc/nginx/sites-available'))
BACKUPS = Path('/var/backups')
SCHEMA = 'questlog.alfador-ai.public-game-info-install.v1'


def transport():
    spec = importlib.util.spec_from_file_location('research_transport_helpers',
        ROOT / 'scripts/security/install_alfador_ai_transport.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def require_root():
    if os.geteuid() != 0 or Path(__file__).resolve() != ROOT / 'scripts/security/install_alfador_public_game_info.py':
        raise RuntimeError('root_and_fixed_installer_required')


def sha(value):
    return hashlib.sha256(value).hexdigest()


def secure(path, helper, private=False, directory=False):
    helper.check_parent_links(path)
    if path.is_symlink():
        raise RuntimeError('managed_path_symlink')
    info = path.stat()
    if info.st_uid != 0 or not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)):
        raise RuntimeError('managed_ownership_or_type_needs_review')
    mode = stat.S_IMODE(info.st_mode)
    if mode & 0o7022 or (private and mode != (0o700 if directory else 0o600)):
        raise RuntimeError('managed_permissions_need_review')


def snapshot(path, helper):
    helper.check_parent_links(path)
    if path.is_symlink():
        raise RuntimeError('managed_path_symlink')
    if not path.exists():
        return None
    secure(path, helper)
    before = path.stat()
    value = path.read_bytes()
    after = path.stat()
    if (before.st_ino, before.st_mtime_ns, before.st_ctime_ns, before.st_size) != (
            after.st_ino, after.st_mtime_ns, after.st_ctime_ns, after.st_size):
        raise RuntimeError('concurrent_configuration_edit')
    return {'sha256': sha(value), 'uid': after.st_uid, 'gid': after.st_gid,
            'mode': stat.S_IMODE(after.st_mode), 'inode': after.st_ino,
            'device': after.st_dev, 'mtime_ns': after.st_mtime_ns,
            'xattrs': {name: sha(os.getxattr(path, name)) for name in os.listxattr(path)}}


def render(value):
    blocks = list(re.finditer(r'^server[ \t]*\{[ \t]*$', value, re.M))
    if len(blocks) != 2:
        raise RuntimeError('unexpected_vhost_layout')
    result, end, changed = [], 0, 0
    active_all = '\n'.join(line.split('#', 1)[0] for line in value.splitlines())
    if active_all.count(INCLUDE) > 1 or '/api/v1/alfador-ai/game-info/' in active_all:
        raise RuntimeError('existing_research_routes_require_review')
    for index, match in enumerate(blocks):
        stop = blocks[index+1].start() if index+1 < len(blocks) else len(value)
        block = value[match.start():stop]
        active = '\n'.join(line.split('#', 1)[0] for line in block.splitlines())
        if len(re.findall(r'^\s*server_name\s+questlog\.casual-heroes\.com;', active, re.M)) != 1:
            raise RuntimeError('unexpected_vhost_identity')
        if re.search(r'^\s*listen\s+(?:\[::\]:)?443(?:\s|;)', active, re.M):
            for directive in ('ssl_verify_client optional;', 'ssl_verify_depth 2;',
                              'ssl_client_certificate /etc/questlog-ai/pki/ca.crt;',
                              'ssl_crl /etc/questlog-ai/pki/ca.crl;'):
                found = re.findall(r'^\s*'+directive.split()[0]+r'\s+[^;]+;', active, re.M)
                if [line.strip() for line in found] != [directive]:
                    raise RuntimeError('existing_mtls_transport_requires_review')
            base = 'include /etc/nginx/snippets/questlog-alfador-ai.conf;'
            if active.count(base) != 1:
                raise RuntimeError('existing_mtls_transport_requires_review')
            if INCLUDE not in active:
                offset = match.end()-match.start()
                block = block[:offset]+'\n    '+INCLUDE+block[offset:]
            changed += 1
        elif INCLUDE in active:
            raise RuntimeError('research_include_outside_https')
        result.append(value[end:match.start()]+block)
        end = stop
    if changed != 1:
        raise RuntimeError('expected_one_https_vhost')
    return ''.join(result)


def vhosts(helper):
    links = {}
    for entry in (VHOST, VHOST.with_name(VHOST.name+'.backup-20261024')):
        if not entry.exists() and not entry.is_symlink():
            continue
        helper.check_parent_links(entry)
        target = entry.resolve(strict=True)
        if target.parent not in VHOST_BASES:
            raise RuntimeError('unexpected_vhost_target')
        secure(target, helper)
        links[str(entry)] = str(target)
    if str(VHOST) not in links:
        raise RuntimeError('vhost_missing')
    return links


def candidates():
    sources = {UNIT: ROOT/'deploy/alfador-ai/public-game-info/questlog-ai-public-game-info.service',
               CONTROL: ROOT/'deploy/alfador-ai/public-game-info/questlog-ai-public-game-refresh.service',
               TIMER: ROOT/'deploy/alfador-ai/public-game-info/questlog-ai-public-game-refresh.timer',
               CONFIG: ROOT/'deploy/alfador-ai/public-game-info/public-game-info.disabled.json',
               SNIPPET: ROOT/'deploy/alfador-ai/public-game-info/questlog-ai-public-game-info.nginx.conf'}
    for source in sources.values():
        if source.is_symlink() or not source.is_file() or source.resolve() != source:
            raise RuntimeError('candidate_source_requires_review')
    content = {path: source.read_bytes() for path, source in sources.items()}
    # Fail closed if a future candidate collapses the independent control path.
    snippet = content[SNIPPET].decode()
    locations = re.findall(r'location = /api/v1/alfador-ai/game-info/([a-z-]+)/ \{(.*?)^\}', snippet, re.M | re.S)
    if sorted(name for name, _ in locations) != ['execute', 'manifest', 'openapi']:
        raise RuntimeError('candidate_research_routes_require_review')
    for name, body in locations:
        expected = '/run/questlog-ai-public-game-info/info.sock'
        if re.findall(r'proxy_pass\s+([^;]+);', body) != ['http://unix:'+expected]:
            raise RuntimeError('candidate_research_socket_requires_review')
    for path in (UNIT, CONTROL):
        unit = content[path].decode()
        for line in ('User=www-data', 'Group=www-data', 'NoNewPrivileges=true'):
            if unit.splitlines().count(line) != 1:
                raise RuntimeError('candidate_service_contract_requires_review')
        if 'questlog_public_game_info.' not in unit:
            raise RuntimeError('candidate_wsgi_requires_review')
    config = json.loads(content[CONFIG])
    if config.get('enabled') is not False or config.get('refresh_enabled') is not False:
        raise RuntimeError('candidate_must_install_disabled')
    return content


def write_receipt(backup, receipt):
    value = (json.dumps(receipt, indent=2)+'\n').encode()
    fd, temporary = tempfile.mkstemp(prefix='.receipt-', dir=backup)
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(value)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, backup/'receipt.json')  # mkstemp is private (0600).
    finally:
        if Path(temporary).exists():
            Path(temporary).unlink()
    return sha(value)


def validate(helper):
    helper.run(['/usr/sbin/nginx', '-t'])
    helper.run(['/usr/bin/systemd-analyze', 'verify', str(UNIT), str(CONTROL), str(TIMER)])


def prepare_cache(helper):
    path=ROOT/'cache/questlog-public-game-info'
    helper.check_parent_links(path)
    parent_fd=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    created=False
    try:
        try:
            os.mkdir(path.name,0o700,dir_fd=parent_fd);created=True
        except FileExistsError:pass
        child_fd=os.open(path.name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent_fd)
        try:
            account=pwd.getpwnam('www-data')
            if created:
                os.fchown(child_fd,account.pw_uid,account.pw_gid)
                os.fchmod(child_fd,0o700)  # Strip inherited setgid on this new directory only.
            info=os.fstat(child_fd)
            if info.st_uid!=account.pw_uid or stat.S_IMODE(info.st_mode)!=0o700:
                raise RuntimeError('existing_public_cache_permissions_require_review')
        finally:os.close(child_fd)
    finally:os.close(parent_fd)


def restore(helper, backup, receipt):
    """Preflight every file before any rollback write; never reload systemd."""
    actions = []
    for item in receipt['files']:
        path = Path(item['path'])
        current = snapshot(path, helper)
        # Includes inode/mtime and metadata, not just matching candidate bytes.
        if current != item['installed_state']:
            raise RuntimeError('concurrent_edit_preserved')
        saved = backup/item['backup'] if item['backup'] else None
        if saved:
            secure(saved, helper)
            if snapshot(saved, helper) != item['backup_state']:
                raise RuntimeError('backup_hash_or_metadata_mismatch')
        actions.append((path, saved, item))
    for index, (path, saved, item) in enumerate(reversed(actions)):
        if snapshot(path, helper) != item['installed_state']:
            raise RuntimeError('concurrent_edit_preserved')
        expected = path.read_bytes()
        if sha(expected) != item['installed_state']['sha256'] or snapshot(path, helper) != item['installed_state']:
            raise RuntimeError('concurrent_edit_preserved')
        if saved:
            if snapshot(saved, helper) != item['backup_state']:
                raise RuntimeError('backup_hash_or_metadata_mismatch')
            original = saved.read_bytes()
            if sha(original) != item['backup_state']['sha256']:
                raise RuntimeError('backup_hash_or_metadata_mismatch')
            helper.atomic_write(path, original, saved, expected=expected)
        else:
            # Exact receipt-bound file, retained privately rather than deleted.
            destination = backup/('removed-'+str(index))
            if destination.exists():
                raise RuntimeError('rollback_destination_exists')
            os.replace(path, destination)
    helper.run(['/usr/sbin/nginx', '-t'])


def install():
    require_root()
    original = transport()
    helper = original.helpers()
    helper.run(['/usr/sbin/nginx', '-t'])
    original.validate_pki(helper)
    account = helper.run(['/usr/bin/systemctl', 'show', 'casualheroes.service', '--property=User', '--property=Group']).splitlines()
    if set(account) != {'User=www-data', 'Group=www-data'}:
        raise RuntimeError('service_identity_needs_review')
    configuration = helper.run(['/usr/sbin/nginx', '-T'])
    if not re.search(r'^user\s+www-data\s*;', configuration, re.M):
        raise RuntimeError('proxy_identity_needs_review')
    for relative in ('.env', 'questlog_public_game_info/public_game_wsgi.py', 'chwebsiteprj/bin/gunicorn',
                     'questlog_public_game_info/public_game_info.openapi.json'):
        helper.run(['/usr/sbin/runuser', '-u', 'www-data', '--', '/usr/bin/test', '-r', str(ROOT/relative)])
    helper.receiver_probe()
    content = candidates()
    observed, states = {}, {}
    for path, value in content.items():
        states[path] = snapshot(path, helper)
        observed[path] = path.read_bytes() if states[path] else None
        if states[path] and states[path]['mode'] != 0o644:
            raise RuntimeError('managed_permissions_need_review')
        if observed[path] not in (None, value):
            raise RuntimeError('existing_candidate_differs')
    links = vhosts(helper)
    for path in map(Path, sorted(set(links.values()))):
        states[path] = snapshot(path, helper)
        observed[path] = path.read_bytes()
        content[path] = render(observed[path].decode()).encode()
    prepare_cache(helper)
    secure(BACKUPS, helper, directory=True)
    backup = Path(tempfile.mkdtemp(prefix='questlog-ai-game-info-', dir=BACKUPS))
    backup.chmod(0o700)
    receipt = {'schema': SCHEMA, 'status': 'prepared', 'backup_directory': str(backup),
        'vhost_links': links, 'files': [], 'registration_changed': False,
        'services_started_or_reloaded': False, 'credentials_issued': False}
    write_receipt(backup, receipt)
    saved = {}
    for index, (path, value) in enumerate(content.items()):
        if snapshot(path, helper) != states[path]:
            raise RuntimeError('concurrent_configuration_edit_before_backup')
        if observed[path] is not None and observed[path] != value:
            destination = backup/('original-'+str(index))
            shutil.copy2(path, destination)
            info = path.stat()
            os.chown(destination, info.st_uid, info.st_gid)
            if destination.read_bytes() != observed[path] or snapshot(path, helper) != states[path]:
                raise RuntimeError('concurrent_edit_before_backup')
            saved[path] = destination
    digest = write_receipt(backup, receipt)
    installed_states = dict(states)
    try:
        if vhosts(helper) != links:
            raise RuntimeError('concurrent_vhost_link_edit')
        for path, value in content.items():
            if snapshot(path, helper) != states[path]:
                raise RuntimeError('concurrent_configuration_edit')
            if value == observed[path]:
                continue
            helper.atomic_write(path, value, saved.get(path), expected=observed[path])
            installed = snapshot(path, helper)
            if installed is None or installed['sha256'] != sha(value):
                raise RuntimeError('concurrent_edit_after_write_preserved')
            installed_states[path] = installed
            receipt['files'].append({'path': str(path), 'installed_state': installed,
                'backup': saved[path].name if path in saved else None,
                'backup_state': snapshot(saved[path], helper) if path in saved else None})
            digest = write_receipt(backup, receipt)
        validate(helper)
        # Catch concurrent changes even to idempotently skipped candidates.
        for path, value in content.items():
            if path.read_bytes() != value or snapshot(path, helper) != installed_states[path]:
                raise RuntimeError('concurrent_configuration_edit')
        receipt['status'] = 'installed_not_reloaded'
        digest = write_receipt(backup, receipt)
    except Exception as exc:
        receipt.update(status='failed_no_reload', reason=helper.safe_reason(exc))
        try:
            restore(helper, backup, receipt)
            receipt['rollback_status'] = 'restored_not_reloaded'
        except Exception as rollback_exc:
            receipt['rollback_status'] = 'incomplete_requires_review'
            receipt['rollback_reason'] = helper.safe_reason(rollback_exc)
        digest = write_receipt(backup, receipt)
    result = {key: receipt[key] for key in ('status', 'registration_changed', 'services_started_or_reloaded')} | {
        'receipt': str(backup/'receipt.json'), 'receipt_sha256': digest,
        'rollback_status': receipt.get('rollback_status')}
    if receipt['status'] == 'installed_not_reloaded':
        result['rollback_command'] = ('sudo /usr/bin/python3 '+str(ROOT/'scripts/security/install_alfador_public_game_info.py')+
            ' --rollback '+str(backup/'receipt.json')+' --receipt-sha256 '+digest)
    return result


def rollback(receipt_path, expected_sha256):
    require_root()
    original = transport()
    helper = original.helpers()
    path = Path(receipt_path)
    backup = path.parent
    if path.name != 'receipt.json' or backup.parent != BACKUPS or not re.fullmatch(r'questlog-ai-game-info-[a-z0-9_]+', backup.name):
        raise RuntimeError('unexpected_receipt_path')
    secure(backup, helper, private=True, directory=True)
    secure(path, helper, private=True)
    value = path.read_bytes()
    if not re.fullmatch('[a-f0-9]{64}', expected_sha256) or sha(value) != expected_sha256:
        raise RuntimeError('receipt_hash_mismatch')
    receipt = json.loads(value)
    if receipt.get('schema') != SCHEMA or receipt.get('backup_directory') != str(backup) or receipt.get('status') != 'installed_not_reloaded':
        raise RuntimeError('receipt_not_rollback_eligible')
    if vhosts(helper) != receipt['vhost_links']:
        raise RuntimeError('concurrent_vhost_link_edit')
    allowed = {UNIT, CONTROL, TIMER, CONFIG, SNIPPET, *map(Path, receipt['vhost_links'].values())}
    seen, saved = set(), set()
    for item in receipt['files']:
        target = Path(item['path'])
        name = item['backup']
        if target not in allowed or target in seen or (name is not None and (
                not re.fullmatch(r'original-[0-9]+', name) or name in saved)):
            raise RuntimeError('unexpected_receipt_target')
        seen.add(target)
        if name:
            saved.add(name)
        elif target not in (UNIT, CONTROL, TIMER, CONFIG, SNIPPET):
            raise RuntimeError('vhost_original_missing')
    helper.run(['/usr/sbin/nginx', '-t'])
    restore(helper, backup, receipt)
    receipt['status'] = 'rolled_back_not_reloaded'
    digest = write_receipt(backup, receipt)
    return {'status': receipt['status'], 'receipt': str(path), 'receipt_sha256': digest,
            'registration_changed': False, 'services_started_or_reloaded': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--install', action='store_true')
    group.add_argument('--rollback', metavar='RECEIPT')
    parser.add_argument('--receipt-sha256')
    args = parser.parse_args()
    if bool(args.rollback) != bool(args.receipt_sha256):
        parser.error('--receipt-sha256 is required only with --rollback')
    try:
        result = install() if args.install else rollback(args.rollback, args.receipt_sha256)
    except Exception as exc:
        reason = str(exc) if type(exc) is RuntimeError and re.fullmatch('[a-z0-9_-]{1,120}', str(exc)) else type(exc).__name__
        result = {'status': 'failed_no_reload', 'reason': reason,
                  'registration_changed': False, 'services_started_or_reloaded': False}
    print(json.dumps(result, indent=2))
    return 0 if result['status'] in ('installed_not_reloaded', 'rolled_back_not_reloaded') else 1


if __name__ == '__main__':
    raise SystemExit(main())
