#!/usr/bin/env python3
"""Build the new-enrollment candidate packet using disposable SQLite fixtures.

No production database, HTTP, registration, credentials or service operations.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
TESTS = ('app.alfador_tracker.test_enrollment', 'app.alfador_tracker.test_status.StatusTests',
    'app.alfador_tracker.tests.TrackerTests', 'app.alfador_tracker.test_journeys.JourneyLifecycleTests',
    'app.alfador_tracker.test_game_data', 'app.alfador_tracker.test_expansion_contract')


def encoded(value):
    return json.dumps(value, indent=2, sort_keys=True, allow_nan=False).encode()+b'\n'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error('Choose a new output; existing packets are preserved.')
    tested = subprocess.run([sys.executable, 'manage.py', 'test', *TESTS, '--keepdb', '--verbosity', '1'],
        cwd=ROOT, capture_output=True, text=True, timeout=120,
        env={**os.environ, 'PYTHONPYCACHEPREFIX': '/tmp/questlog-pycache'})
    count = re.search(r'Ran (\d+) tests? in', tested.stdout+tested.stderr)
    if tested.returncode or not count:
        raise SystemExit('Source test gate failed; no packet created. Run the listed tests for diagnostics.')
    sys.path.insert(0, str(ROOT))
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'casualsite.settings')
    import django
    django.setup()
    from jsonschema import Draft202012Validator
    from app.alfador_tracker import enrollment as core
    from app.alfador_tracker.openapi_enrollment import document
    from app.alfador_tracker.test_enrollment import EnrollmentTests

    spec = document()
    entries = {'enrollment/openapi.json': encoded(spec)}
    for name in ('EnrollmentRequest','EnrollmentRequestState','EnrollmentConsume','EnrollmentReceipt','EnrollmentManifest'):
        schema = spec['components']['schemas'][name]
        Draft202012Validator.check_schema(schema)
        entries['enrollment/schemas/'+name+'.json'] = encoded(schema)
    fixture = EnrollmentTests('test_exact_round_trip_does_not_change_gameplay_legacy_keys_or_scope')
    try:
        fixture.setUp()
        pending = fixture.begin()
        fixture.approve(pending)
        consume = fixture.approved_data(pending)
        with fixture.db() as db:
            approved = core.get(db, fixture.principal, pending['id'], now=fixture.now)
            descriptor = core.descriptor(db)
        receipt = fixture.consume(pending, consume)
        # Never export even a disposable approval capability. These are explicit
        # nonfunctional placeholders, not permits usable against a real request.
        approved['approval_permit'] = '0'*64
        consume['approval_permit'] = '0'*64
        for label, schema, value in (
            ('request','EnrollmentRequest', fixture.data), ('pending','EnrollmentRequestState',pending),
            ('approved','EnrollmentRequestState',approved), ('consume','EnrollmentConsume',consume),
            ('receipt','EnrollmentReceipt',receipt), ('capability','EnrollmentManifest',descriptor)):
            Draft202012Validator(spec['components']['schemas'][schema]).validate(value)
            entries['enrollment/examples/'+label+'.json'] = encoded(value)
    finally:
        fixture.doCleanups()
    text = (ROOT/'deploy/alfador-tracker/remaining-independent-contracts.md').read_text()
    section = text[text.index('## Owner-approved new enrollment'):]
    entries['enrollment/HANDOFF.md'] = section.encode()
    sources = ('app/alfador_tracker/enrollment.py','app/alfador_tracker/enrollment_schema.py',
        'app/alfador_tracker/enrollment_views.py','app/alfador_tracker/openapi_enrollment.py',
        'app/alfador_tracker/protocol.py','app/alfador_tracker/schema.py','app/alfador_tracker/service.py',
        'app/alfador_tracker/views.py','app/alfador_tracker/urls.py','app/alfador_tracker/test_enrollment.py',
        'app/management/commands/manage_tracker_enrollment.py',
        'app/questlog_web/templates/alfador_tracker/enrollment.html',
        'app/questlog_web/templates/alfador_tracker/consent.html')
    entries['enrollment/acceptance-receipt.json'] = encoded({
        'status': 'source_tested_not_activated', 'date': '2026-11-08',
        'tests_passed': int(count.group(1)), 'test_suites': TESTS,
        'source_sha256': {name: hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in sources},
        'examples_are_disposable_synthetic_records': True, 'approval_permits_are_nonfunctional_placeholders': True,
        'production_schema_changed': False, 'production_registration_changed': False,
        'production_credentials_issued': False, 'production_services_restarted': False,
        'live_private_enrollment_verified': False, 'mysql_concurrency_verified': False,
        'desktop_lock_preservation_verified': False,
        'legacy_migration_verified': False, 'real_time_tracking_verified': False,
        'pending': ['backup and explicit enrollment schema/scope-capacity installation',
            'disposable MySQL concurrency/revocation checks', 'explicit operator registration',
            'operator source reload and public discovery verification',
            'fresh Desktop PKCE consent and owner-confirmed real-device acceptance'],
        'next_separate_release': 'liveness/event ingestion and durable low-latency authoritative updates'})
    # Reject accidentally exported live-shaped access/refresh/code credentials.
    for raw in entries.values():
        if re.search(rb'qat[arc]_[A-Za-z0-9_-]{43}', raw):
            raise SystemExit('Credential-shaped material detected; no packet created.')
    entries['manifest.json'] = encoded({'schema':'questlog.tracker-enrollment-handoff.v1',
        'files':{name:{'sha256':hashlib.sha256(raw).hexdigest(),'bytes':len(raw)} for name,raw in sorted(entries.items())}})
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(args.output, 'x', compression=ZIP_DEFLATED) as archive:
        for name, raw in sorted(entries.items()):
            archive.writestr(name, raw)
    with ZipFile(args.output) as archive:
        manifest = json.loads(archive.read('manifest.json'))
        for name, info in manifest['files'].items():
            raw = archive.read(name)
            if len(raw)!=info['bytes'] or hashlib.sha256(raw).hexdigest()!=info['sha256']:
                raise SystemExit('Packet integrity verification failed.')
    print(json.dumps({'packet':str(args.output),'tests_passed':int(count.group(1)),
        'files':len(entries),'sha256':hashlib.sha256(args.output.read_bytes()).hexdigest(),
        'production_activated':False}))


if __name__=='__main__':
    main()
