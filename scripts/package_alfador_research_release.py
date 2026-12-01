"""Build one exclusive-create non-secret Core/Desktop/operator review packet.

No credential/account reads, schema installation, activation or service control.
The ZIP is a component review snapshot, not an executable whole-site installer.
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


def encoded(value):
    return (json.dumps(value, indent=2, sort_keys=True, allow_nan=False)+'\n').encode()


def build(destination):
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'casualsite.settings')
    import django
    django.setup()
    from jsonschema import Draft202012Validator
    from app.alfador_ai.research_wire import document as authorization
    from app.alfador_ai.research_broker_wire import document as broker
    from app.alfador_ai import research_adapters
    from app.corvus_gateway.game_services import CALCULATIONS
    from app.alfador_tracker import openapi_enrollment, openapi_gameplay, openapi_status, openapi_game_data
    from scripts.security.check_staged_secrets import scan_lines

    sources = set()
    for directory in ('app/alfador_ai', 'app/alfador_tracker', 'app/corvus_gateway'):
        sources.update((ROOT/directory).glob('*.py'))
    for directory in ('app/questlog_web/templates/alfador_ai', 'app/questlog_web/templates/alfador_tracker'):
        sources.update((ROOT/directory).glob('*.html'))
    for name in ('manage_alfador_ai.py', 'manage_alfador_ai_research.py', 'manage_tracker_enrollment.py',
                 'manage_tracker_gameplay.py', 'manage_tracker_unlink.py', 'manage_tracker_correction.py'):
        sources.add(ROOT/'app/management/commands'/name)
    for name in ('install_alfador_ai_research.py', 'verify_alfador_ai_research.py',
                 'activate_alfador_ai_research.py', 'run_research_activation_tests.py',
                 'test_activate_alfador_ai_research.py', 'test_verify_alfador_ai_research.py',
                 'install_alfador_ai_transport.py', 'install_alfador_ai_activity.py',
                 'install_tracker_logging.py', 'verify_tracker_logging.py', 'install_tracker_gameplay_stream.py'):
        sources.add(ROOT/'scripts/security'/name)
    sources.update(ROOT/path for path in ('app/questlog_web/urls.py', 'app/gunicorn_logging.py',
        'app/security_logging.py', 'scripts/package_alfador_research_release.py',
        'scripts/package_tracker_handoff.py', 'scripts/publish_alfador_handoff.py'))
    for path in (ROOT/'deploy/alfador-ai').glob('*'):
        if path.is_file() and path.suffix in ('.py', '.conf', '.service', '.timer'):
            sources.add(path)
    files = {'source/'+str(path.relative_to(ROOT)): path.read_bytes() for path in sorted(sources)}
    files['README.md'] = (ROOT/'deploy/alfador-ai/research-pilot-activation-20261111.md').read_bytes()
    files['BASE_EXECUTION_PACKET.md'] = (ROOT/'deploy/alfador-ai/SERVER_A_EXECUTION_PACKET.md').read_bytes()
    for path in (ROOT/'deploy/alfador-ai').glob('research-*.json'):
        files[path.name] = path.read_bytes()
    for path in (ROOT/'deploy/alfador-tracker').glob('*handoff*.md'):
        files['tracker/'+path.name] = path.read_bytes()
    files['tracker/openapi.json'] = (ROOT/'app/alfador_tracker/openapi.json').read_bytes()
    for name in ('tracker-unlink.openapi.json', 'tracker-unlink.fixtures.json'):
        files['tracker/'+name] = (ROOT/'deploy/alfador-tracker/contracts'/name).read_bytes()
    for name in ('editor-er.json', 'editor-err.json'):
        files['tracker/examples/'+name] = (ROOT/'deploy/alfador-tracker/examples'/name).read_bytes()
    for name, generate in (('enrollment', openapi_enrollment.document), ('gameplay', openapi_gameplay.document),
                           ('status', openapi_status.document), ('game-data', openapi_game_data.document)):
        files['tracker/'+name+'.openapi.json'] = encoded(generate())
    for path in (ROOT/'deploy/game-data-api').glob('server-a-ffxiv-*'):
        if path.is_file() and path.suffix in ('.json', '.md'):
            files['ffxiv/'+path.name] = path.read_bytes()
    files['ffxiv-capability-matrix.json'] = (ROOT/'deploy/game-data-api/server-a-ffxiv-capability-matrix.v1.json').read_bytes()
    files['FFXIV_INTEGRATION_EXECUTION_DIRECTIVE.md'] = (ROOT/'deploy/game-data-api/FFXIV_INTEGRATION_EXECUTION_DIRECTIVE.md').read_bytes()
    for path in (ROOT/'deploy/handoff-sync').rglob('*'):
        if path.is_file():
            files['handoff-sync/'+str(path.relative_to(ROOT/'deploy/handoff-sync'))] = path.read_bytes()
    auth, api = authorization(), broker()
    for document in (auth, api):
        for schema in document['components']['schemas'].values():
            Draft202012Validator.check_schema(schema)
    files['research-authorization.openapi.json'] = encoded(auth)
    files['research-broker.openapi.json'] = encoded(api)
    files['core-v3-receipt.schema.json'] = encoded({'$schema': 'https://json-schema.org/draft/2020-12/schema',
        '$ref': '#/components/schemas/CoreConnectionReceiptV3', 'components': auth['components']})
    files['core-v3-receipt.fixtures.json'] = (ROOT/'deploy/alfador-ai/core-v3-receipt.fixtures.json').read_bytes()
    validator = Draft202012Validator({**auth, '$ref': '#/components/schemas/CoreConnectionReceiptV3'})
    core_fixtures = json.loads(files['core-v3-receipt.fixtures.json'])
    for name in ('research_permission_without_private_context', 'conversation_only'):
        validator.validate(core_fixtures[name])
    if any(validator.is_valid(case['receipt']) for case in core_fixtures['invalid_cases']):
        raise RuntimeError('Invalid Core receipt fixture accepted')
    unlink_doc = json.loads(files['tracker/tracker-unlink.openapi.json'])
    unlink_fixtures = json.loads(files['tracker/tracker-unlink.fixtures.json'])
    for name in ('linked', 'unlinked', 'never_enrolled', 'stale_revision', 'foreign_or_missing'):
        schema = 'Error' if name in ('stale_revision', 'foreign_or_missing') else 'TrackerLink'
        Draft202012Validator({**unlink_doc, '$ref': '#/components/schemas/'+schema}).validate(unlink_fixtures[name])
    files['operation-matrix.json'] = encoded({'schema': 'questlog.ai-research-operation-matrix.v1',
        'registration_enabled': False, 'games': {game: research_adapters.matrix(game) for game in CALCULATIONS}})
    files['acceptance.json'] = (ROOT/'deploy/alfador-ai/research-candidate-acceptance.json').read_bytes()
    from copy import deepcopy
    from scripts.package_tracker_handoff import fixture_inputs
    from app.corvus_gateway.build_analysis import analyze_build
    references = fixture_inputs()
    for reference in references:
        args = reference['input']
        expected = analyze_build(reference['game'], deepcopy(args['snapshot']), deepcopy(args['equipment']))
        if expected != analyze_build(reference['game'], deepcopy(args['snapshot']), deepcopy(args['equipment'])):
            raise RuntimeError('Native reference is not repeatable')
        if expected['game_version'] != {'elden_ring': '1.17.3', 'err': '2.3.8.1'}[reference['game']]:
            raise RuntimeError('Native reference release changed')
        reference['expected'] = expected
    files['public-calculations/eight-native-reference-results.json'] = encoded({
        'schema': 'questlog.ai-research.native-reference-results.v1', 'synthetic_only': True,
        'entrypoint': 'app.corvus_gateway.build_analysis.analyze_build',
        'desktop_parity_verified': False, 'fixtures': references})
    for path in (ROOT/'deploy/alfador-ai').glob('research-*-receipt.json'):
        files['receipts/'+path.name] = path.read_bytes()
    git = lambda *args: subprocess.check_output(['git', *args], cwd=ROOT, text=True).strip()
    dirty = set(git('diff', '--name-only', 'HEAD').splitlines()) | set(git('ls-files', '--others', '--exclude-standard').splitlines())
    files['SOURCE-IDENTITY.json'] = encoded({'schema': 'questlog.ai-research.source-identity.v1',
        'commit': git('rev-parse', 'HEAD'), 'branch': git('branch', '--show-current'),
        'component_not_standalone_site': True, 'native_data_archives_included': False,
        'snapshot_files_differing_from_commit': sorted(str(p.relative_to(ROOT)) for p in sources if str(p.relative_to(ROOT)) in dirty),
        'source_sha256': {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(sources)}})
    findings = scan_lines((name, n, line) for name, data in files.items()
        for n, line in enumerate(data.decode('utf-8').splitlines(), 1))
    if findings:
        raise RuntimeError('Packet secret guard failed: '+repr([(f.path, f.line, f.rule) for f in findings]))
    for path in sources:
        if path.read_bytes() != files['source/'+str(path.relative_to(ROOT))]:
            raise RuntimeError('Concurrent source edit; regenerate packet')
    files['MANIFEST.sha256'] = ''.join(hashlib.sha256(data).hexdigest()+'  '+name+'\n'
        for name, data in sorted(files.items())).encode()
    with zipfile.ZipFile(destination, 'x', compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in sorted(files.items()):
            archive.writestr(name, data)
    checksum = hashlib.sha256(destination.read_bytes()).hexdigest()
    with Path(str(destination)+'.sha256').open('x') as handle:
        handle.write(checksum+'  '+destination.name+'\n')
    with zipfile.ZipFile(destination) as archive:
        for name, data in files.items():
            if archive.read(name) != data:
                raise RuntimeError('Archive verification failed')
    return {'path': str(destination), 'sha256': checksum, 'files': len(files),
        'secret_guard': 'passed', 'archive_verified': True, 'registration_enabled': False}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    print(json.dumps(build(parser.parse_args().output), sort_keys=True))
