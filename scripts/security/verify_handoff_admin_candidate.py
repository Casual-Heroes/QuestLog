#!/usr/bin/env python3
"""Read-only exact source/context check before an explicitly approved installation."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import zipfile

ROOT=Path('/srv/ch-webserver')
FIXED={
 'app/management/commands/manage_handoff_reviews.py',
 'app/admin_operations/templates/questlog_web/partials/handoff_reviews.html',
 'app/questlog_web/static/questlog_web/handoff-reviews.20261114.js',
 'scripts/verify_handoff_reviews_mysql.py','scripts/security/verify_handoff_admin_candidate.py',
 'deploy/handoff-sync/linux/questlog-handoff-review.service','deploy/handoff-sync/linux/questlog-handoff-review.timer',
 'deploy/handoff-sync/ADMIN-REVIEW-20261114.md'}
CONTEXT={'casualsite/urls.py','app/admin_operations/templates/questlog_web/admin.html'}


def verify(archive,expected):
    if not re.fullmatch('[a-f0-9]{64}',expected or ''):raise ValueError('approved_archive_sha256_required')
    path=Path(archive)
    if path.is_symlink() or not path.is_file() or path.stat().st_size>32*1024*1024:raise ValueError('invalid_archive')
    raw=path.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=expected:raise ValueError('approved_archive_changed')
    with zipfile.ZipFile(path) as zipped:
        if sum(i.file_size for i in zipped.infolist())>16*1024*1024 or len(zipped.namelist())>100:raise ValueError('invalid_archive')
        value=json.loads(zipped.read('SOURCE-IDENTITY.json'))
        sources=value['source_sha256'];context=value['integration_context_sha256']
        if set(context)!=CONTEXT:raise ValueError('invalid_context_inventory')
        for name,digest in {**sources,**context}.items():
            relative=Path(name)
            package_file=relative.parts[:1]==('questlog_handoff_reviews',) and len(relative.parts)==2 and relative.suffix=='.py'
            if (name not in FIXED|CONTEXT and not package_file) or not re.fullmatch('[a-f0-9]{64}',digest):raise ValueError('invalid_source_inventory')
            current=ROOT/relative
            if current.is_symlink() or not current.is_file() or any(p.is_symlink() for p in current.parents):raise ValueError('source_path_changed')
            if hashlib.sha256(current.read_bytes()).hexdigest()!=digest:raise ValueError('approved_source_or_context_changed')
    return {'status':'approved_candidate_source_verified','source_files':len(sources),'integration_contexts':len(context),
        'production_mutated':False,'artifact_execution':False}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--archive',type=Path,required=True);parser.add_argument('--expected-sha256',required=True)
    args=parser.parse_args()
    try:print(json.dumps(verify(args.archive,args.expected_sha256)))
    except Exception as error:
        reason=str(error) if type(error) is ValueError and re.fullmatch('[a-z0-9_]{1,100}',str(error)) else 'candidate_source_not_verified'
        print(json.dumps({'status':'not_verified','reason':reason,'production_mutated':False}));sys.exit(1)
