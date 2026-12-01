"""Deterministic non-secret activity integration packet; no env/credential reads."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.alfador_ai.activity import descriptor
from app.alfador_ai.activity_contract import document as activity_document
from app.alfador_ai.wire import document


def build(destination):
    def encoded(value):
        return (json.dumps(value, indent=2, sort_keys=True) + '\n').encode()
    fixture = json.loads((ROOT / 'deploy/alfador-ai/activity-proposal-v1/fixtures.json').read_text())
    fixture.update(schema='questlog.alfador-ai.activity-fixtures.v1', status='synthetic_not_live_evidence')
    entries = {
        'SERVER_A_HANDOFF.md': (ROOT / 'deploy/alfador-ai/ACTIVITY_SERVER_A_HANDOFF.md').read_bytes(),
        'acceptance-state.json': (ROOT / 'deploy/alfador-ai/activity-acceptance.json').read_bytes(),
        'openapi.json': encoded(document()), 'activity.openapi.json': encoded(activity_document()),
        'activity-manifest-disabled.json': encoded(descriptor(False)), 'fixtures.json': encoded(fixture),
    }
    source = [*sorted((ROOT / 'app/alfador_ai').glob('*.py')),
        ROOT / 'app/questlog_web/steam_activity_shared.py', ROOT / 'app/questlog_web/views_auth.py',
        ROOT / 'app/corvus_gateway/steam_activity.py', ROOT / 'app/corvus_gateway/test_steam_activity.py',
        ROOT / 'app/management/commands/manage_alfador_ai.py',
        ROOT / 'scripts/security/install_alfador_ai_activity.py',
        *[ROOT / 'deploy/alfador-ai' / name for name in ('activity.gunicorn.py', 'activity.service', 'activity.nginx.conf')],
        ROOT / 'app/questlog_web/templates/alfador_ai/consent.html',
    ]
    entries['source-digests.json'] = encoded({str(path.relative_to(ROOT)):
        hashlib.sha256(path.read_bytes()).hexdigest() for path in source})
    entries['MANIFEST.sha256'] = ''.join(hashlib.sha256(data).hexdigest() + '  ' + name + '\n'
        for name, data in sorted(entries.items())).encode()
    with zipfile.ZipFile(destination, 'x', compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in sorted(entries.items()):
            archive.writestr(name, data)
    return {'file': str(destination), 'files': len(entries),
        'sha256': hashlib.sha256(destination.read_bytes()).hexdigest(), 'activity_enabled': False,
        'live_acceptance_claimed': False}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(build(args.output), sort_keys=True))
