"""Export non-secret consumer schemas and the exact local adapter candidate.

No database/account reads, credential issuance, registration or service changes.
This is a validation snapshot, not a standalone deployable server distribution.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def build(destination):
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'casualsite.settings')
    import django
    django.setup()
    from jsonschema import Draft202012Validator
    from app.corvus_gateway.openapi_game_data import document as core_document
    from app.alfador_tracker.openapi_game_data import document as desktop_document
    from app.corvus_gateway.game_contracts import contract
    from app.corvus_gateway.game_services import CALCULATIONS, INTELLIGENCE_GAMES
    from scripts.security.check_staged_secrets import scan_lines

    def encoded(value):
        return (json.dumps(value, indent=2, sort_keys=True) + '\n').encode()

    def git(*args):
        return subprocess.check_output(['git', *args], cwd=ROOT, text=True).strip()

    sources = sorted(set([
        *list((ROOT / 'app/corvus_gateway').glob('*.py')),
        *[ROOT / 'app/alfador_tracker' / name for name in (
            'game_data.py', 'openapi_game_data.py', 'discovery.py', 'urls.py',
            'protocol.py', 'schema.py', 'service.py', 'views.py', 'consent_ui.py',
            'test_game_data.py', 'tests.py',
        )],
        ROOT / 'app/management/commands/manage_alfador_tracker.py',
        ROOT / 'scripts/package_all_game_api_candidate.py',
    ]))
    entries = {'source/' + str(path.relative_to(ROOT)): path.read_bytes() for path in sources}
    for path in (ROOT / 'app/corvus_gateway/README.md', ROOT / 'deploy/game-data-api/server-a-handoff.md',
                 ROOT / 'deploy/game-data-api/20261111-server-a-reconciliation.md',
                 ROOT / 'deploy/game-data-api/AI_RESEARCH_CONTRACT_PROPOSAL.md',
                 ROOT / 'deploy/alfador-tracker/recovery-tracking-handoff-20261110.md'):
        entries['docs/' + path.name] = path.read_bytes()
    head, branch = git('rev-parse', 'HEAD'), git('branch', '--show-current')
    state = {'schema': 'questlog.all-game-api.source-state.v1',
        'source_root': str(ROOT), 'branch': branch, 'base_commit': head,
        'base_commit_does_not_contain_uncommitted_candidate': True,
        'uncommitted_candidate': True, 'standalone_server_distribution': False,
        'live_endpoint_acceptance_claimed': False, 'credentials_included': False,
        'native_calculators_and_release_tables_not_bundled': True,
        'files': {str(path.relative_to(ROOT)): hashlib.sha256(entries['source/' + str(path.relative_to(ROOT))]).hexdigest()
            for path in sources}}
    entries['SOURCE-STATE.json'] = encoded(state)
    for name, document in (('corvus-all-games.openapi.json', core_document()),
                            ('desktop-all-games.openapi.json', desktop_document())):
        for schema in document.get('components', {}).get('schemas', {}).values():
            Draft202012Validator.check_schema(schema)
        entries[name] = encoded(document)
    matrix = {}
    contracts = 0
    for game, operations in CALCULATIONS.items():
        matrix[game] = {'calculations': list(operations), 'recorded_intelligence': game in INTELLIGENCE_GAMES,
            'source_support_only_not_authenticated_acceptance': True}
        for operation in operations:
            value = contract(game, operation)
            Draft202012Validator.check_schema(value['request_schema'])
            entries[f'calculation-contracts/{game}/{operation}.json'] = encoded(value)
            contracts += 1
    entries['game-operation-matrix.json'] = encoded(matrix)
    entries['README.md'] = b'''# Server A all-game API source candidate

This ZIP was assembled from the local Server A checkout. The adapter expansion
is uncommitted; the base commit is NOT a published commit of this candidate.
Use SOURCE-STATE.json and MANIFEST.sha256 to identify the exact source snapshot.

Start with corvus-all-games.openapi.json for Core and the per-game calculation
contracts. desktop-all-games.openapi.json uses a separate client, credential,
scope and opaque private-resource identities. Do not mix their authentication.

source/app/corvus_gateway contains the current adapter implementation and tests.
This is a consumer-validation bundle, not a standalone server installation.
Native website calculators, extracted game tables, media and runtime configuration
are not included. Request bodies retain the native validators specified in each
calculation contract; an open object schema is not a complete native build model.

The operation matrix reports declarations, not proof that every installed
release, private route, owner grant or upstream service passed live acceptance.
The older handoff contains historical counts/tests; do not treat those as a new
test run. No private player data, credentials or AI delegation is granted here.
Existing independent AI conversation/activity grants do not authorize these
Corvus or Desktop game-data routes merely because schemas are provided.
'''
    findings = scan_lines((name, number, line) for name, data in entries.items()
        for number, line in enumerate(data.decode('utf-8').splitlines(), 1))
    if findings:
        raise RuntimeError('Candidate secret guard findings: ' + repr([(f.path, f.line, f.rule) for f in findings]))
    for path in sources:
        if path.read_bytes() != entries['source/' + str(path.relative_to(ROOT))]:
            raise RuntimeError('Concurrent source change; regenerate candidate')
    if git('rev-parse', 'HEAD') != head or git('branch', '--show-current') != branch:
        raise RuntimeError('Source branch changed during packaging')
    entries['MANIFEST.sha256'] = ''.join(hashlib.sha256(value).hexdigest() + '  ' + name + '\n'
        for name, value in sorted(entries.items())).encode()
    with zipfile.ZipFile(destination, 'x', compression=zipfile.ZIP_DEFLATED) as archive:
        for name, value in sorted(entries.items()):
            archive.writestr(name, value)
    with zipfile.ZipFile(destination) as archive:
        if archive.testzip() is not None:
            raise RuntimeError('ZIP integrity check failed')
        for name, value in entries.items():
            if archive.read(name) != value:
                raise RuntimeError('ZIP member verification failed')
    return {'file': str(destination), 'sha256': hashlib.sha256(destination.read_bytes()).hexdigest(),
        'files': len(entries), 'games': len(matrix), 'calculation_contracts': contracts,
        'branch': branch, 'base_commit': head, 'uncommitted_candidate': True,
        'schema_and_archive_checks': 'passed', 'secret_guard': 'passed', 'live_acceptance_claimed': False}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(build(args.output), sort_keys=True))
