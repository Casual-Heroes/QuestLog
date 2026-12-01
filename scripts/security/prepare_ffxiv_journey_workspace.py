#!/usr/bin/env python3
"""Exact reviewed website-source pin refresh; no schema, grants or service changes.

The app-wide native inventories include URL/access code. Refresh only the four
reviewed website files (plus the already-reviewed Tracker repair for the dormant
FFXIV inventory). Refuse all other drift. Preserve versions and game-data bytes.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT=Path('/srv/ch-webserver')
REVIEWED={
    'app/ffxiv/tests/test_template_ownership.py':'393cd0d2aa3d2a4e85dd53689e94d9a03d5523b0958c9471c494e8a0dd194961',
    'app/ffxiv/urls.py':'b1c335bca4312dab2d0b772e0cb81c91df3b3067f36677815bc6586a8081056a',
    'app/questlog_web/hub_access.py':'f663fdd8dc0671001241d9bd8f91fdc0a2a6f7d667d4cf5c3e3dd32fda7da70a',
    'app/questlog_web/views_soulslike.py':'0081ec5505f1b5181ffced18b833e83ab53360ed14fa48d38f56c6482d270600',
}


def check(value,code):
    if not value:
        raise RuntimeError(code)


def prepare(db):
    from sqlalchemy import select
    from app.alfador_ai import research_sessions_schema as s,research_pins as p
    from questlog_public_research import pin_repair
    reviewed={**pin_repair.REVIEWED,**REVIEWED}
    for name,digest in reviewed.items():
        check(p.entry('err',name)['sha256']==digest,'reviewed_source_changed')
    result=[]
    rows=db.execute(select(s.releases).where(s.releases.c.game.in_(('elden_ring','err','ffxiv')))).mappings()
    for row in rows:
        wrapper=json.loads(row['document_json'])
        check(len(wrapper['files'])==1,'unexpected_pin_layout')
        artifact=wrapper['files'][0]
        import re
        check(re.fullmatch(r'app/runtime_data/ai_research_pins/research-native-dependencies-[a-f0-9]{64}\.json',artifact['path']), 'unexpected_pin_path')
        path=ROOT/artifact['path']
        check(not any(item.is_symlink() for item in (path,*path.parents)) and path.stat().st_size<4*1024*1024,'unsafe_pin_path')
        raw=path.read_bytes()
        check(hashlib.sha256(raw).hexdigest()==artifact['sha256'],'pin_integrity_changed')
        document=json.loads(raw)
        check(document['game']==row['game'] and document['version']==wrapper['version'],'pin_version_mismatch')
        changed=[]
        for entry in document['files']:
            actual=p.entry(row['game'],entry['path'])
            if actual!=entry:
                check(entry['path'] in reviewed and actual['sha256']==reviewed[entry['path']],'unreviewed_dependency_changed')
                changed.append(entry['path']);entry.update(actual)
        check(set(REVIEWED)<=set(item['path'] for item in document['files']),'reviewed_dependency_missing')
        p.verify(document)
        data=[item for item in document['files'] if not item['path'].endswith('.py')]
        check(hashlib.sha256(p.canonical(data)).hexdigest()==wrapper['data_digest'],'game_data_changed')
        raw=p.canonical(document);digest=hashlib.sha256(raw).hexdigest()
        new_pin={**wrapper,'calculator_digest':hashlib.sha256(p.canonical([item for item in document['files'] if item['path'].endswith('.py')])).hexdigest(),
            'files':[{'path':'app/runtime_data/ai_research_pins/research-native-dependencies-'+digest+'.json','sha256':digest}]}
        result.append({'game':row['game'],'before':row['document_json'],'new_pin':new_pin,
            'document':document,'raw':raw,'changed_paths':changed})
    check({'elden_ring','err'}<=set(item['game'] for item in result),'existing_game_pins_missing')
    return result


def main(apply):
    check(Path(__file__).resolve()==ROOT/'scripts/security/prepare_ffxiv_journey_workspace.py','fixed_path_required')
    check(not apply or os.geteuid()==0,'root_required_for_apply')
    os.chdir(ROOT);sys.path.insert(0,str(ROOT))
    try:
        import django
    except ImportError:
        executable=str(ROOT/'chwebsiteprj/bin/python')
        os.execv(executable,[executable,'-I',str(Path(__file__).resolve()),*sys.argv[1:]])
    os.environ.setdefault('DJANGO_SETTINGS_MODULE','casualsite.settings');django.setup()
    from app.alfador_tracker.database import session
    from questlog_public_research import pin_repair
    with session() as db:
        prepared=prepare(db)
    changes={item['game']:item['changed_paths'] for item in prepared}
    result={'schema':'questlog.ffxiv-workspace-pin-refresh.v1','status':'reviewed_source_verified',
        'changed_paths':changes,'services_restarted':False,'credentials_or_grants_changed':False,
        'game_versions_or_data_changed':False,'ffxiv_ingestion_enabled':False}
    if apply and any(changes.values()):
        for directory in (Path('/var'),Path('/var/backups')):
            stat=directory.stat()
            check(not directory.is_symlink() and stat.st_uid==0 and not stat.st_mode&0o022,'unsafe_backup_parent')
        backup=Path(tempfile.mkdtemp(prefix='questlog-ffxiv-workspace-',dir='/var/backups'));backup.chmod(0o700)
        with session() as db:
            pin_repair.apply(db,prepared,backup)
        result.update(status='reviewed_source_repinned',backup_directory=str(backup),
            old_research_sessions_require_fresh_release_context=True)
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check',action='store_true');mode.add_argument('--apply',action='store_true')
    arguments=parser.parse_args()
    try:
        print(json.dumps(main(arguments.apply),indent=2))
    except Exception as exc:
        import re
        code=str(exc) if type(exc) is RuntimeError and re.fullmatch('[a-z0-9_]{1,100}',str(exc)) else 'workspace_pin_check_failed'
        print(json.dumps({'status':'not_complete','reason':code,'services_restarted':False}));sys.exit(1)
