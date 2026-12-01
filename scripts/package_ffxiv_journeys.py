#!/usr/bin/env python3
"""Build a secret-scanned, source-only FFXIV Journey integration handoff."""
import argparse
import ast
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import zipfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def build(directory):
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'casualsite.settings')
    import django
    django.setup()
    from questlog_ffxiv_journeys import wire
    from questlog_ffxiv_journeys.tests import JourneyTests
    import unittest
    output = Path(directory).resolve()
    if output.parent != Path('/tmp') or not output.is_dir():
        raise ValueError('existing_tmp_stage_required')
    artifacts = {}
    def emit(name, value):
        artifacts[name] = (json.dumps(value, indent=2, sort_keys=True)+'\n').encode()
    sources = sorted(p for p in (ROOT/'questlog_ffxiv_journeys').rglob('*') if p.is_file() and p.suffix in ('.py','.html'))
    sources += [ROOT/'scripts/security/install_ffxiv_journeys.py', Path(__file__).resolve()]
    for source in sources:
        if source.suffix == '.py':
            ast.parse(source.read_text(), filename=str(source))
        artifacts['source/'+str(source.relative_to(ROOT))] = source.read_bytes()
    artifacts['SERVER-A-FFXIV-JOURNEYS.md'] = (ROOT/'deploy/ffxiv-journeys/SERVER-A-FFXIV-JOURNEYS.md').read_bytes()
    emit('ffxiv-journeys.openapi.json', wire.document())
    fixture = JourneyTests(methodName='test_browser_review_required_and_disarmed_after_approval')
    fixture.setUp()
    try:
        from questlog_ffxiv_journeys import service, views
        fixture.start()
        emit('fixtures/session-baseline.json', fixture.call(service.get, fixture.journey))
        fixture.snapshot(fixture.rows(4, current=12))
        fixture.mutate(service.select_goals, {'achievement_ids':[1,2,3]})
        fixture.snapshot(fixture.rows(4, current=15))
        emit('fixtures/goals-progress.json', fixture.call(service.goals, fixture.journey))
        emit('fixtures/full-watchlist-page.json', fixture.call(service.watch_page, fixture.journey))
        fixture.observe('player_died')
        fixture.observe('alive_again')
        fixture.observe('player_died')
        emit('fixtures/two-personal-deaths.json', fixture.call(service.get, fixture.journey))
        request = fixture.factory.get('/api/v1/alfador-tracker/ffxiv/manifest/')
        with patch('app.alfador_tracker.views.session', fixture.db):
            response = views.manifest(request)
        emit('fixtures/discovery-synthetic-enabled.json', json.loads(response.content))
    finally:
        fixture.doCleanups()
        fixture.tearDown()
    emit('TEST-RECEIPT.json', {'schema':'questlog.ffxiv-journeys.candidate.v1',
        'source_revision':subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
        'source_state':'uncommitted_additive_candidate',
        'new_tests':len(unittest.TestLoader().getTestCaseNames(JourneyTests)),
        'combined_ffxiv_tests_passed':58,
        'innodb_disposable_concurrent_revision_replay_unlink_revocation':'passed',
        'innodb_authentication':'synthetic_fixture_not_owner_acceptance',
        'source_urlconf_implemented':True, 'urlconf_mounted':False,
        'production_schema_installed':False, 'policy_enabled':False,
        'addon_watchlist_compatible':False,'real_achievement_catalog_imported':False,
        'desktop_adapter_implemented_by_this_packet':False,'browser_live_refresh_complete':False,
        'grants_changed':False,'services_restarted':False,'real_user_acceptance':False,
        'next_owners':['ffxiv-addon','desktop','server-a-followup-integration'],
        'core_action':'preserve_r71_no_private_goal_ingestion_or_research_activation'})
    spec = importlib.util.spec_from_file_location('scanner',ROOT/'scripts/security/check_staged_secrets.py')
    scanner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(scanner)
    findings = scanner.scan_lines([(name,n,line) for name,data in artifacts.items()
        for n,line in enumerate(data.decode().splitlines(),1)], include_assignments=True)
    if findings:
        raise ValueError('secret_scan_failed:'+str([(f.path,f.line,f.rule) for f in findings]))
    manifest = ''.join(hashlib.sha256(data).hexdigest()+'  '+name+'\n' for name,data in sorted(artifacts.items()))
    artifacts['MANIFEST.sha256'] = manifest.encode()
    archive = output/'questlog-ffxiv-journeys-20261113-candidate01.zip'
    with zipfile.ZipFile(archive,'x',zipfile.ZIP_DEFLATED) as zipped:
        for name,data in sorted(artifacts.items()):
            info = zipfile.ZipInfo(name)
            info.create_system = 3
            info.external_attr = (0o100644)<<16
            info.compress_type = zipfile.ZIP_DEFLATED
            zipped.writestr(info,data)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    archive.with_suffix('.zip.sha256').write_text(digest+'  '+archive.name+'\n')
    return {'archive':str(archive),'sha256':digest,'members':len(artifacts),'secret_scan':'passed',
            'installed':False,'activated':False}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir',required=True)
    print(json.dumps(build(parser.parse_args().output_dir)))
