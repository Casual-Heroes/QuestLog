"""Package only explicit non-secret AI integration contracts; never read .env."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.alfador_ai.wire import document, descriptor, fixtures


def build(destination):
    source_files = [
        *sorted((ROOT / 'app/alfador_ai').glob('*.py')),
        ROOT / 'app/management/commands/manage_alfador_ai.py',
        ROOT / 'app/questlog_web/urls.py', ROOT / 'app/alfador_tracker/middleware.py',
        *sorted((ROOT / 'app/questlog_web/templates/alfador_ai').glob('*.html')),
        ROOT / 'deploy/alfador-ai/introspection.gunicorn.py',
        ROOT / 'deploy/alfador-ai/introspection.nginx.conf',
        ROOT / 'deploy/alfador-ai/introspection.service',
        ROOT / 'deploy/alfador-ai/prune.service', ROOT / 'deploy/alfador-ai/prune.timer',
        ROOT / 'scripts/security/install_alfador_ai_transport.py',
        ROOT / 'scripts/security/provision_alfador_ai_pki.py',
    ]
    progress_path = ROOT / 'deploy/alfador-ai/installation-acceptance.json'
    progress = json.loads(progress_path.read_text()) if progress_path.exists() else None
    receipt = {'schema': 'questlog.alfador-ai.source-receipt.v1', 'version': '1.0.0',
        'source_sha256': {str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest() for path in source_files},
        'production_installation_performed': bool(progress and progress.get('schema_installed')),
        'installation_evidence': 'installation-acceptance.json' if progress else None,
        'credentials_issued': False,
        'services_reloaded_by_operator': bool(progress and progress.get('services_restarted_by_operator')),
        'mtls_live_acceptance_claimed': bool(progress and progress.get('live_mtls_verified')),
        'desktop_or_core_live_acceptance_claimed': False}
    def encoded(value):
        return (json.dumps(value, indent=2, sort_keys=True) + '\n').encode()
    entries = {
        'SERVER_A_HANDOFF.md': (ROOT / 'deploy/alfador-ai/SERVER_A_HANDOFF.md').read_bytes(),
        'CORE_DESKTOP_NEXT_STEPS.md': (ROOT / 'deploy/alfador-ai/CORE_DESKTOP_NEXT_STEPS.md').read_bytes(),
        'core-trust-contract-v1.json': (ROOT / 'deploy/alfador-ai/core-trust-contract-v1.json').read_bytes(),
        'openapi.json': encoded(document()), 'manifest-disabled-example.json': encoded(descriptor(False)),
        'introspection-fixtures.json': encoded(fixtures()), 'source-implementation-receipt.json': encoded(receipt),
    }
    if progress:
        entries['installation-acceptance.json'] = encoded(progress)
        entries['manifest-enabled-receipt.json'] = encoded(descriptor(bool(progress.get('registration_enabled'))))
    for name in ('ca.crt', 'core-server-b.crt', 'ca.crl'):
        path = Path('/var/lib/questlog-ai-public') / name
        if path.is_symlink():
            raise RuntimeError('Refusing symlinked public certificate')
        if path.exists():
            value = path.read_bytes()
            if b'PRIVATE KEY' in value:
                raise RuntimeError('Private key material is forbidden in handoff')
            if name == 'core-server-b.crt' and progress and hashlib.sha256(value).hexdigest() != progress.get('client_certificate_sha256'):
                raise RuntimeError('Public certificate differs from verified receipt')
            entries['public-certificates/' + name] = value
    entries['prepare-core-csr.sh'] = (ROOT / 'deploy/alfador-ai/prepare-core-csr.sh').read_bytes()
    entries['MANIFEST.sha256'] = ''.join(hashlib.sha256(data).hexdigest() + '  ' + name + '\n' for name, data in sorted(entries.items())).encode()
    with zipfile.ZipFile(destination, 'x', compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in sorted(entries.items()):
            archive.writestr(name, data)
    return {'file': str(destination), 'sha256': hashlib.sha256(destination.read_bytes()).hexdigest(),
        'files': len(entries), 'server_a_pilot_enabled': bool(progress and progress.get('registration_enabled')),
        'end_to_end_acceptance_claimed': False}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(build(args.output), sort_keys=True))
