#!/usr/bin/env python3
"""Collect FFXIV Journey assets and the cache-versioned shared device vault.

The active deployment uses StaticFilesStorage. Refuse a manifest backend rather
than replace a full-site manifest with a two-file manifest. No unrelated assets.
"""
import hashlib
import os
from pathlib import Path
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
VAULT='questlog_web/device_journey_vault.js'
ASSETS=('ffxiv_journeys/workspace.20261113-1.css','ffxiv_journeys/workspace.20261113-1.js',VAULT)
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


class JourneyFinder(BaseFinder):
    def list(self,ignore_patterns):
        for name in ASSETS:
            yield name,FileSystemStorage(location=source_root(name))


def source_root(name):
    return ROOT/('app/journeys/static' if name == VAULT else 'app/ffxiv/static')


def main():
    if staticfiles_storage.__class__.__name__ != 'StaticFilesStorage':
        raise RuntimeError('Use the full reviewed collectstatic process for this storage backend.')
    for name in ASSETS:
        source=source_root(name)/name
        target=Path(settings.STATIC_ROOT)/name
        for path in (source,target):
            if any(part.is_symlink() for part in (path,*path.parents)):
                raise RuntimeError('Refusing symlinked asset paths.')
        if target.exists() and target.read_bytes()!=source.read_bytes():
            if name != VAULT:
                raise RuntimeError('Versioned asset collision: increment the asset version.')
            # This existing shared filename is query-versioned in both guest
            # templates. Keep a recoverable copy before the normal static copy.
            descriptor,backup=tempfile.mkstemp(prefix='questlog-device-journey-vault-',suffix='.js')
            with os.fdopen(descriptor,'wb') as stream:
                stream.write(target.read_bytes())
            print('Previous shared vault backup: '+backup)
    with override_settings(STATICFILES_FINDERS=['scripts.collect_ffxiv_journey_assets.JourneyFinder']):
        call_command('collectstatic',interactive=False,verbosity=0)
    for name in ASSETS:
        source=source_root(name)/name;target=Path(settings.STATIC_ROOT)/name
        if target.read_bytes()!=source.read_bytes():
            raise RuntimeError('Collected asset integrity mismatch.')
        print(name+' '+hashlib.sha256(target.read_bytes()).hexdigest())


if __name__=='__main__':
    main()
