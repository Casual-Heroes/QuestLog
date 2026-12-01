#!/usr/bin/env python3
"""Immutable non-secret component handoff, not a whole-site installer."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def build(output):
    from scripts.security.check_staged_secrets import scan_lines
    sources=set()
    for directory in ('questlog_ffxiv_journeys','app/ffxiv/static/ffxiv_journeys'):
        sources.update(path for path in (ROOT/directory).rglob('*') if path.is_file()
                       and '__pycache__' not in path.parts and path.suffix in ('.py','.html','.json','.css','.js'))
    for name in ('app/ffxiv/urls.py','app/ffxiv/tests/route_contract.json',
                 'app/ffxiv/tests/test_template_ownership.py',
                 'app/ffxiv/templates/questlog_web/ffxiv_journeys.html',
                 'app/ffxiv/templates/questlog_web/ffxiv_tools_hub.html',
                 'app/questlog_web/hub_access.py','app/questlog_web/views_soulslike.py',
                 'app/questlog_web/templates/questlog_web/partials/sl_personal_run_card.html',
                 'scripts/security/install_ffxiv_journeys.py',
                 'scripts/security/prepare_ffxiv_journey_workspace.py',
                 'scripts/collect_ffxiv_journey_assets.py',
                 'scripts/test_ffxiv_journey_browser.py','scripts/test_ffxiv_journey_browser.cjs',
                 'scripts/package_ffxiv_journey_workspace.py','deploy/ffxiv-journeys/WORKSPACE-INTEGRATION.md'):
        sources.add(ROOT/name)
    payload={str(path.relative_to(ROOT)):path.read_bytes() for path in sorted(sources)}
    findings=scan_lines((name,line_number,line) for name,data in payload.items()
        for line_number,line in enumerate(data.decode('utf-8').splitlines(),1))
    if findings:
        raise RuntimeError('Package secret scan failed: '+', '.join(f'{f.path}:{f.line}:{f.rule}' for f in findings))
    tests=Path('/tmp/ffxiv-workspace-final-test-receipt02.log').read_text()
    builder=Path('/tmp/ffxiv-builder-regressions-final.log').read_text()
    if 'Ran 191 tests' not in tests or not tests.rstrip().endswith('OK') or 'Ran 8 tests' not in builder or not builder.rstrip().endswith('OK'):
        raise RuntimeError('Current regression receipts required.')
    browser=json.loads(next(line for line in Path('/tmp/ffxiv-browser-pass07.log').read_text().splitlines() if line.startswith('{')))
    innodb=json.loads(Path('/tmp/ffxiv-canonical-innodb-final.json').read_text())
    if browser['status']!='passed' or innodb['status']!='passed':
        raise RuntimeError('Passing browser and InnoDB receipts required.')
    receipt={'schema':'questlog.ffxiv-workspace.acceptance.v1','date':'2026-11-13',
        'status':'source_tested_assets_collected_owner_reload_pending',
        'canonical_journey_flow':True,'isolated_product_preview':False,
        'default_hub_access':'vip_staff','private_owner_records':True,
        'tests_passed':199,'browser':browser,'innodb':innodb,'secret_scan':'passed',
        'native_ingestion_mounted':False,'native_extension_schema_installed':False,
        'production_services_restarted':False,'research_pins_applied':False,
        'operator_dependency':'sudo apply of reviewed source pins, then owner restart',
        'player_records_changed':False,'grant_or_scope_changes':False,'real_user_acceptance':False,
        'source_commit_base':subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
        'source_state':'uncommitted component working tree; unrelated changes excluded'}
    payload['ACCEPTANCE.json']=(json.dumps(receipt,indent=2,sort_keys=True)+'\n').encode()
    payload['MANIFEST.sha256']=(''.join(hashlib.sha256(data).hexdigest()+'  '+name+'\n' for name,data in sorted(payload.items()))).encode()
    output.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(output,'x',compression=zipfile.ZIP_DEFLATED) as archive:
        for name,data in sorted(payload.items()):
            archive.writestr(name,data)
    with zipfile.ZipFile(output) as archive:
        for line in archive.read('MANIFEST.sha256').decode().splitlines():
            expected,name=line.split('  ',1)
            if hashlib.sha256(archive.read(name)).hexdigest()!=expected:
                raise RuntimeError('Archive integrity mismatch.')
    digest=hashlib.sha256(output.read_bytes()).hexdigest()
    with output.with_suffix(output.suffix+'.sha256').open('x') as stream:
        stream.write(digest+'  '+output.name+'\n')
    instructions=output.parent/'FFXIV-JOURNEY-WORKSPACE-20261113-INSTRUCTIONS.md'
    with instructions.open('xb') as stream:
        stream.write((ROOT/'deploy/ffxiv-journeys/WORKSPACE-INTEGRATION.md').read_bytes())
    return {'artifact':str(output),'sha256':digest,'members':len(payload),'secret_scan':'passed',
            'instructions':str(instructions),'installation_or_activation':False}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True,type=Path)
    args=parser.parse_args()
    print(json.dumps(build(args.output),indent=2))
