#!/usr/bin/env python3
"""Bounded operator install: fixed AI listener, certificate trust and location.

No service start/reload, account credential issuance or pilot activation.
Shared-host optional mTLS requires explicit operator acknowledgement.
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

ROOT = Path('/srv/ch-webserver')
PKI = Path('/etc/questlog-ai/pki')
CERT_SHA256 = 'fba1d6dfe4c8dac50be54f1d88c393a1dac338e9f5d0daa1cba3bb20383bfad0'
VHOST = Path('/etc/nginx/sites-enabled/questlog.casual-heroes.com')
SNIPPET = Path('/etc/nginx/snippets/questlog-alfador-ai.conf')
UNIT = Path('/etc/systemd/system/questlog-ai-introspection.service')
PRUNE = Path('/etc/systemd/system/questlog-ai-prune.service')
TIMER = Path('/etc/systemd/system/questlog-ai-prune.timer')
PUBLIC = Path('/var/lib/questlog-ai-public')
INCLUDE = 'include /etc/nginx/snippets/questlog-alfador-ai.conf;'
TLS = (
    'ssl_client_certificate /etc/questlog-ai/pki/ca.crt;',
    'ssl_crl /etc/questlog-ai/pki/ca.crl;',
    'ssl_verify_client optional;',
    'ssl_verify_depth 2;',
)


def helpers():
    path = ROOT / 'scripts/security/install_tracker_logging.py'
    spec = importlib.util.spec_from_file_location('ai_transport_install_helpers', path)
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


def render(value):
    starts = list(re.finditer(r'^server[ \t]*\{[ \t]*$', value, re.M))
    if len(starts) != 2:
        raise RuntimeError('unexpected_vhost_layout')
    result, end, count = [], 0, 0
    for index, match in enumerate(starts):
        stop = starts[index + 1].start() if index + 1 < len(starts) else len(value)
        block = value[match.start():stop]
        active = '\n'.join(line for line in block.splitlines() if not line.lstrip().startswith('#'))
        if len(re.findall(r'^\s*server_name\s+questlog\.casual-heroes\.com;', active, re.M)) != 1:
            raise RuntimeError('unexpected_vhost_identity')
        if re.search(r'^\s*listen\s+(?:\[::\]:)?443(?:\s|;)', active, re.M):
            if '/api/v1/alfador-ai/introspect/' in active:
                raise RuntimeError('existing_introspection_location_needs_review')
            for prefix in ('ssl_client_certificate', 'ssl_crl', 'ssl_verify_client', 'ssl_verify_depth'):
                found = re.findall(r'^\s*' + prefix + r'\s+[^;]+;', active, re.M)
                expected = next(item for item in TLS if item.startswith(prefix + ' '))
                if len(found) > 1 or any(line.strip() != expected for line in found):
                    raise RuntimeError('existing_tls_policy_needs_review')
            if active.count(INCLUDE) > 1:
                raise RuntimeError('duplicate_ai_include')
            missing = [line for line in (INCLUDE, *TLS) if line not in active]
            if missing:
                offset = match.end() - match.start()
                block = block[:offset] + '\n    ' + '\n    '.join(missing) + block[offset:]
            count += 1
        result.append(value[end:match.start()] + block)
        end = stop
    if count != 1:
        raise RuntimeError('expected_one_https_vhost')
    return ''.join(result)


def validate_pki(helper):
    for path in (PKI.parent, PKI, PKI / 'ca.key', PKI / 'ca.crt', PKI / 'ca.crl', PKI / 'core-server-b.crt'):
        helper.check_parent_links(path)
        if path.is_symlink() or not path.exists() or path.stat().st_uid != 0:
            raise RuntimeError('pki_ownership_needs_review')
        if stat.S_IMODE(path.stat().st_mode) != (0o700 if path.is_dir() else 0o600):
            raise RuntimeError('pki_permissions_need_review')
    if hashlib.sha256((PKI / 'core-server-b.crt').read_bytes()).hexdigest() != CERT_SHA256:
        raise RuntimeError('core_certificate_checksum_mismatch')
    helper.run(['/usr/bin/openssl', 'verify', '-CAfile', str(PKI / 'ca.crt'), '-CRLfile', str(PKI / 'ca.crl'),
                '-crl_check', '-purpose', 'sslclient', str(PKI / 'core-server-b.crt')])
    san = helper.run(['/usr/bin/openssl', 'x509', '-in', str(PKI / 'core-server-b.crt'), '-noout', '-ext', 'subjectAltName'])
    if [line.strip() for line in san.splitlines() if line.strip()][1:] != ['URI:urn:alfador:workload:alfador-core-server-b']:
        raise RuntimeError('unexpected_core_certificate_identity')
    helper.run(['/usr/bin/openssl', 'x509', '-in', str(PKI / 'core-server-b.crt'), '-noout', '-checkend', '86400'])


def install():
    if os.geteuid() != 0:
        raise RuntimeError('root_required_run_with_sudo')
    if Path(__file__).resolve() != ROOT / 'scripts/security/install_alfador_ai_transport.py':
        raise RuntimeError('unexpected_installer_location')
    helper = helpers()
    helper.run(['/usr/sbin/nginx', '-t'])
    validate_pki(helper)
    account = helper.run(['/usr/bin/systemctl', 'show', 'casualheroes.service', '--property=User', '--property=Group']).splitlines()
    if set(account) != {'User=www-data', 'Group=www-data'}:
        raise RuntimeError('service_identity_needs_review')
    configuration = helper.run(['/usr/sbin/nginx', '-T'])
    if not re.search(r'^user\s+www-data\s*;', configuration, re.M):
        raise RuntimeError('proxy_identity_needs_review')
    for path in (ROOT / '.env', ROOT / 'app/alfador_ai/introspection_wsgi.py', ROOT / 'chwebsiteprj/bin/gunicorn'):
        helper.run(['/usr/sbin/runuser', '-u', 'www-data', '--', '/usr/bin/test', '-r', str(path)])
    helper.receiver_probe()
    content = {UNIT: (ROOT / 'deploy/alfador-ai/introspection.service').read_bytes(),
               PRUNE: (ROOT / 'deploy/alfador-ai/prune.service').read_bytes(),
               TIMER: (ROOT / 'deploy/alfador-ai/prune.timer').read_bytes(),
               SNIPPET: (ROOT / 'deploy/alfador-ai/introspection.nginx.conf').read_bytes()}
    observed = {}
    for path in content:
        helper.check_parent_links(path)
        if path.is_symlink():
            raise RuntimeError('managed_destination_symlink')
        observed[path] = path.read_bytes() if path.exists() else None
        if path.exists() and (path.stat().st_uid != 0 or stat.S_IMODE(path.stat().st_mode) != 0o644):
            raise RuntimeError('managed_permissions_need_review')
        if observed[path] not in (None, content[path]):
            raise RuntimeError('existing_candidate_differs')
    for entry in (VHOST, VHOST.with_name(VHOST.name + '.backup-20261024')):
        if not entry.exists():
            continue
        path = entry.resolve(strict=True)
        if not any(path.is_relative_to(base) for base in (Path('/etc/nginx/sites-enabled'), Path('/etc/nginx/sites-available'))):
            raise RuntimeError('unexpected_vhost_target')
        helper.check_parent_links(path)
        observed[path] = path.read_bytes()
        content[path] = render(observed[path].decode()).encode()
    if len(content) == 4:
        raise RuntimeError('vhost_missing')
    if PUBLIC.is_symlink():
        raise RuntimeError('public_certificate_export_symlink')
    if not PUBLIC.exists():
        PUBLIC.mkdir(mode=0o755)
    if PUBLIC.stat().st_uid != 0 or PUBLIC.stat().st_mode & 0o022:
        raise RuntimeError('public_certificate_export_permissions')
    for name in ('ca.crt', 'core-server-b.crt', 'ca.crl'):
        path = PUBLIC / name
        if path.is_symlink():
            raise RuntimeError('public_certificate_export_symlink')
        value = (PKI / name).read_bytes()
        if path.exists() and path.read_bytes() != value:
            raise RuntimeError('existing_public_certificate_differs')
        content[path] = value
        observed[path] = path.read_bytes() if path.exists() else None
    backup = Path(tempfile.mkdtemp(prefix='questlog-ai-transport-', dir='/var/backups'))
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
            if value == observed[path]:
                continue
            helper.atomic_write(path, value, saved.get(path), expected=observed[path])
            changed.append(path)
        helper.run(['/usr/sbin/nginx', '-t'])
        helper.run(['/usr/bin/systemd-analyze', 'verify', str(UNIT), str(PRUNE), str(TIMER)])
        receipt = {'status': 'installed_not_reloaded', 'backup_directory': str(backup),
            'installed_paths': [str(path) for path in content], 'core_certificate_sha256': CERT_SHA256,
            'public_certificates_directory': str(PUBLIC), 'private_keys_exported': False,
            'shared_host_optional_mtls': True, 'registration_changed': False,
            'services_started_or_reloaded': False, 'credentials_issued': False,
            'operator_commands': ['sudo systemctl daemon-reload',
                'sudo systemctl enable --now questlog-ai-introspection.service',
                'sudo systemctl enable --now questlog-ai-prune.timer',
                'sudo systemctl restart casualheroes', 'sudo systemctl reload nginx']}
        target = backup / 'receipt.json'
        target.write_text(json.dumps(receipt, indent=2) + '\n')
        target.chmod(0o600)
        return receipt
    except Exception as exc:
        issues = helper.rollback(changed, saved, content, backup)
        return {'status': 'failed_no_production_reload', 'reason': helper.safe_reason(exc),
            'backup_directory': str(backup), 'rollback_issues': issues,
            'services_started_or_reloaded': False, 'registration_changed': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--install', action='store_true', required=True)
    parser.add_argument('--confirm-shared-host-optional-mtls', action='store_true', required=True,
        help='Approve requesting optional client certificates on this HTTPS vhost. Ordinary visitors need no certificate; only introspection requires one.')
    parser.parse_args()
    try:
        result = install()
    except Exception as exc:
        result = {'status': 'failed_no_production_reload',
            'reason': str(exc) if type(exc) is RuntimeError and re.fullmatch('[a-z0-9_-]+', str(exc)) else type(exc).__name__,
            'services_started_or_reloaded': False, 'registration_changed': False}
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
