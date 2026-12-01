#!/usr/bin/env python3
"""Build a credential-free status contract packet from disposable test records.

Runs source tests; never contacts production APIs or changes registrations.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
TESTS = ('app.alfador_tracker.test_status.StatusTests',
    'app.alfador_tracker.tests.TrackerTests',
    'app.alfador_tracker.test_journeys.JourneyLifecycleTests',
    'app.alfador_tracker.test_expansion_contract')


def encoded(value):
    return json.dumps(value, indent=2, sort_keys=True, allow_nan=False).encode()+b'\n'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error('Output already exists; choose a new packet name.')
    run = subprocess.run([sys.executable, 'manage.py', 'test', *TESTS,
        '--keepdb', '--verbosity', '1'], cwd=ROOT, capture_output=True, text=True,
        env={**os.environ, 'PYTHONPYCACHEPREFIX': '/tmp/questlog-pycache'}, timeout=120)
    result = re.search(r'Ran (\d+) tests? in', run.stdout+run.stderr)
    if run.returncode or not result:
        raise SystemExit('Source test gate failed; no packet created. Run the documented tests for diagnostics.')
    sys.path.insert(0, str(ROOT))
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'casualsite.settings')
    import django
    django.setup()
    from jsonschema import Draft202012Validator
    from app.alfador_tracker import reads, status
    from app.alfador_tracker.openapi_status import document
    from app.alfador_tracker.test_status import StatusTests

    spec = document()
    entries = {'tracker-status/openapi.json': encoded(spec),
        'tracker-status/capability-descriptor.example.json': encoded({
            'example_only': True, 'not_live_registration_evidence': True,
            'descriptor': status.descriptor(False, [])}),
        'tracker-status/HANDOFF.md': (ROOT/'deploy/alfador-tracker/tracker-status-read-handoff-20261108.md').read_bytes(),
        'tracker-status/LIVE-TRACKING-GAPS.md': (ROOT/'deploy/alfador-tracker/tracker-live-tracking-gaps-20261108.md').read_bytes()}
    clear = {'boss_key': 'synthetic-encounter-a', 'is_defeated': 1, 'defeated_at': None}
    second = {**clear, 'boss_key': 'synthetic-encounter-b'}
    vectors = []
    for name, total, bosses, expected in (
        ('overall-not-boss-attributed', 7, [clear, second], (2, 3.5)),
        ('no-clears', 7, [], (0, None)),
        ('zero-deaths', 0, [clear], (1, 0.0)),
        ('unknown-total', None, [clear], (1, None)),
        ('duplicate-clear', 7, [clear, clear], (1, 7.0)),
        ('unknown-encounter', 7, [{**clear, 'boss_key': None}], (None, None)),
        ('reversed-clear-with-old-timestamp', 7, [{**clear, 'is_defeated': 0, 'defeated_at': 1700000000}], (0, None)),
        ('imported-total', 2544, [clear], (1, 2544.0))):
        actual = status.overall_death_metric(total, bosses)
        if actual!=expected:
            raise SystemExit('Metric acceptance vector failed; no packet created.')
        vectors.append({'name': name, 'total_deaths': total, 'boss_rows': bosses,
            'expected': {'defeated_bosses': actual[0], 'overall_deaths_per_boss': actual[1]}})
    entries['tracker-status/examples/overall-deaths-per-boss-vectors.json'] = encoded(vectors)
    fixture = StatusTests('test_exact_schemas_for_summary_and_every_page')
    try:
        fixture.setUp()
        # Only this disposable in-memory SQLite owner is used. No player records.
        with patch.object(reads, 'data_version', return_value='2.3.8.1'), patch.object(status.time, 'time', return_value=1700000100):
            for section in ('summary', *status.CHILDREN):
                value = fixture.read(section)
                path = status.ROOT+'me/journeys/{journey_id}/status/'+('' if section=='summary' else section+'/')
                schema = spec['paths'][path]['get']['responses']['200']['content']['application/json']['schema']
                Draft202012Validator(schema).validate(value)
                entries[f'tracker-status/schemas/{section}.schema.json'] = encoded(schema)
                entries[f'tracker-status/examples/{section}.json'] = encoded(value)
    finally:
        fixture.doCleanups()
    sources = ('app/alfador_tracker/status.py', 'app/alfador_tracker/openapi_status.py',
        'app/alfador_tracker/test_status.py', 'app/alfador_tracker/views.py', 'app/alfador_tracker/urls.py')
    entries['tracker-status/acceptance-receipt.json'] = encoded({
        'date': '2026-11-08', 'status': 'source_tested_not_live_verified',
        'tests_passed': int(result.group(1)), 'test_suites': list(TESTS),
        'source_sha256': {name: hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in sources},
        'database_used_for_tests': 'disposable_sqlite', 'schema_examples_validated': True,
        'production_services_restarted': False, 'production_credentials_issued': False,
        'production_registration_changed': False, 'production_schema_changed': False,
        'authenticated_live_acceptance': False, 'mysql_concurrency_verified': False,
        'desktop_enablement_approved_by_this_receipt': False,
        'pending': ['operator deployment/reload', 'production public discovery verification',
            'owner-authorized private read/revocation acceptance', 'MySQL snapshot concurrency and large-run latency']})
    entries['manifest.json'] = encoded({'schema': 'questlog.tracker-status-handoff.v1',
        'files': {name: {'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw)} for name, raw in sorted(entries.items())}})
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(args.output, 'x', compression=ZIP_DEFLATED) as archive:
        for name, raw in sorted(entries.items()):
            archive.writestr(name, raw)
    with ZipFile(args.output) as archive:
        manifest = json.loads(archive.read('manifest.json'))
        for name, expected in manifest['files'].items():
            raw = archive.read(name)
            if len(raw)!=expected['bytes'] or hashlib.sha256(raw).hexdigest()!=expected['sha256']:
                raise SystemExit('Packet integrity verification failed.')
    print(json.dumps({'packet': str(args.output), 'sha256': hashlib.sha256(args.output.read_bytes()).hexdigest(),
        'tests_passed': int(result.group(1)), 'files': len(entries), 'live_verified': False}))


if __name__=='__main__':
    main()
