#!/usr/bin/env python3
"""Collect only the versioned handoff/dispatcher assets, never unrelated edits."""
import hashlib
import os
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','casualsite.settings')
import django
django.setup()
from django.conf import settings
from django.contrib.staticfiles.finders import BaseFinder
from django.contrib.staticfiles.storage import staticfiles_storage
from django.core.files.storage import FileSystemStorage
from django.core.management import call_command
from django.test import override_settings

ASSETS=('questlog_web/handoff-reviews.20261116-workflow01.css','questlog_web/handoff-reviews.20261116-simple03.js','questlog_web/questlog-dispatcher.20261116-receipt03.js','questlog_web/questlog-dispatcher.20261117-visible01.js')

class HandoffFinder(BaseFinder):
    def list(self,ignore_patterns):
        for name in ASSETS:
            yield name,FileSystemStorage(location=ROOT/'app/questlog_web/static')

def main():
    if staticfiles_storage.__class__.__name__!='StaticFilesStorage':
        raise RuntimeError('Manifest backend requires a full separately reviewed collectstatic.')
    for name in ASSETS:
        source=ROOT/'app/questlog_web/static'/name
        target=Path(settings.STATIC_ROOT)/name
        for path in (source,target):
            if any(part.is_symlink() for part in (path,*path.parents)):
                raise RuntimeError('Symlinked asset path refused.')
        if target.exists() and target.read_bytes()!=source.read_bytes():
            raise RuntimeError('Versioned asset collision: use a new version.')
    with override_settings(STATICFILES_FINDERS=['scripts.collect_handoff_review_assets.HandoffFinder']):
        call_command('collectstatic',interactive=False,verbosity=0)
    for name in ASSETS:
        raw=(ROOT/'app/questlog_web/static'/name).read_bytes()
        if (Path(settings.STATIC_ROOT)/name).read_bytes()!=raw:
            raise RuntimeError('Collected asset integrity mismatch.')
        print(name+' '+hashlib.sha256(raw).hexdigest())

if __name__=='__main__':main()
