#!/usr/bin/env python3
"""Install fixed activity transport only. Never start/reload or enable grants."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile

ROOT = Path('/srv/ch-webserver')
UNIT = Path('/etc/systemd/system/questlog-ai-activity.service')
SNIPPET = Path('/etc/nginx/snippets/questlog-alfador-ai-activity.conf')
INCLUDE = 'include /etc/nginx/snippets/questlog-alfador-ai-activity.conf;'


def transport():
    spec = importlib.util.spec_from_file_location('activity_transport_helpers', ROOT / 'scripts/security/install_alfador_ai_transport.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def render(value):
    blocks = list(re.finditer(r'^server[ \t]*\{[ \t]*$', value, re.M))
    if len(blocks) != 2:
        raise RuntimeError('unexpected_vhost_layout')
    result, end, changed = [], 0, 0
    for index, match in enumerate(blocks):
        stop = blocks[index + 1].start() if index + 1 < len(blocks) else len(value)
        block = value[match.start():stop]
        active = '\n'.join(line for line in block.splitlines() if not line.lstrip().startswith('#'))
        if re.search(r'^\s*listen\s+(?:\[::\]:)?443(?:\s|;)', active, re.M):
            required = ['server_name questlog.casual-heroes.com;', 'ssl_verify_client optional;',
                'ssl_client_certificate /etc/questlog-ai/pki/ca.crt;', 'ssl_crl /etc/questlog-ai/pki/ca.crl;',
                'include /etc/nginx/snippets/questlog-alfador-ai.conf;']
            if any(active.count(line) != 1 for line in required) or '/api/v1/alfador-ai/steam-activity/' in active:
                raise RuntimeError('existing_mtls_transport_requires_review')
            if active.count(INCLUDE) > 1:
                raise RuntimeError('duplicate_activity_include')
            if INCLUDE not in active:
                offset = match.end() - match.start()
                block = block[:offset] + '\n    ' + INCLUDE + block[offset:]
            changed += 1
        result.append(value[end:match.start()] + block)
        end = stop
    if changed != 1:
        raise RuntimeError('expected_one_https_vhost')
    return ''.join(result)


def install():
    if os.geteuid() != 0 or Path(__file__).resolve() != ROOT / 'scripts/security/install_alfador_ai_activity.py':
        raise RuntimeError('root_and_fixed_installer_required')
    original = transport()
    helper = original.helpers()
    helper.run(['/usr/sbin/nginx', '-t'])
    original.validate_pki(helper)
    account = helper.run(['/usr/bin/systemctl', 'show', 'casualheroes.service', '--property=User', '--property=Group']).splitlines()
    if set(account) != {'User=www-data', 'Group=www-data'}:
        raise RuntimeError('service_identity_needs_review')
    for path in (ROOT / '.env', ROOT / 'app/alfador_ai/activity_wsgi.py', ROOT / 'chwebsiteprj/bin/gunicorn'):
        helper.run(['/usr/sbin/runuser', '-u', 'www-data', '--', '/usr/bin/test', '-r', str(path)])
    helper.receiver_probe()
    content = {UNIT: (ROOT / 'deploy/alfador-ai/activity.service').read_bytes(),
               SNIPPET: (ROOT / 'deploy/alfador-ai/activity.nginx.conf').read_bytes()}
    observed = {}
    for path, value in content.items():
        helper.check_parent_links(path)
        if path.is_symlink():
            raise RuntimeError('managed_destination_symlink')
        observed[path] = path.read_bytes() if path.exists() else None
        if path.exists() and (path.stat().st_uid != 0 or stat.S_IMODE(path.stat().st_mode) != 0o644):
            raise RuntimeError('managed_permissions_need_review')
        if observed[path] not in (None, value):
            raise RuntimeError('existing_candidate_differs')
    for entry in (original.VHOST, original.VHOST.with_name(original.VHOST.name + '.backup-20261024')):
        if not entry.exists():
            continue
        path = entry.resolve(strict=True)
        if not any(path.is_relative_to(base) for base in (Path('/etc/nginx/sites-enabled'), Path('/etc/nginx/sites-available'))):
            raise RuntimeError('unexpected_vhost_target')
        helper.check_parent_links(path)
        if path.stat().st_uid != 0 or path.stat().st_mode & 0o022:
            raise RuntimeError('vhost_permissions_need_review')
        observed[path] = path.read_bytes()
        content[path] = render(observed[path].decode()).encode()
    if len(content) == 2:
        raise RuntimeError('vhost_missing')
    backup = Path(tempfile.mkdtemp(prefix='questlog-ai-activity-', dir='/var/backups'))
    backup.chmod(0o700)
    saved, changed = {}, []
    for index, path in enumerate(content):
        if observed[path] is not None:
            destination = backup / ('original-' + str(index))
            shutil.copy2(path, destination)
            if destination.read_bytes() != observed[path]:
                raise RuntimeError('concurrent_edit_before_backup')
            saved[path] = destination
    try:
        for path, value in content.items():
            if value != observed[path]:
                helper.atomic_write(path, value, saved.get(path), expected=observed[path])
                changed.append(path)
        helper.run(['/usr/sbin/nginx', '-t'])
        helper.run(['/usr/bin/systemd-analyze', 'verify', str(UNIT)])
        result = {'status': 'installed_not_reloaded', 'backup_directory': str(backup),
            'installed_paths': list(map(str, content)), 'registration_changed': False,
            'credentials_issued': False, 'services_started_or_reloaded': False,
            'operator_commands': ['sudo systemctl daemon-reload', 'sudo systemctl enable --now questlog-ai-activity.service',
                'sudo systemctl restart questlog-ai-introspection', 'sudo systemctl restart casualheroes', 'sudo systemctl reload nginx']}
        receipt = backup / 'receipt.json'
        receipt.write_text(json.dumps(result, indent=2) + '\n')
        receipt.chmod(0o600)
        return result
    except Exception as exc:
        return {'status': 'failed_no_reload', 'reason': helper.safe_reason(exc), 'backup_directory': str(backup),
            'rollback_issues': helper.rollback(changed, saved, content, backup), 'registration_changed': False}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--install', required=True, action='store_true')
    parser.parse_args()
    try:
        result = install()
    except Exception as exc:
        result = {'status': 'failed_no_reload', 'reason': str(exc) if type(exc) is RuntimeError and re.fullmatch('[a-z0-9_-]+', str(exc)) else type(exc).__name__,
            'registration_changed': False, 'services_started_or_reloaded': False}
    print(json.dumps(result, indent=2))
