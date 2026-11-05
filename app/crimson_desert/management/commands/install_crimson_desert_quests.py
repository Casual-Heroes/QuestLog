"""Stage the pinned player quest handoff; never execute archive scripts."""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import tempfile
import zipfile

from django.core.management.base import BaseCommand, CommandError
from app.crimson_desert import quests, wiki_data


class Command(BaseCommand):
    help = 'Verify and stage the reviewed Crimson Desert player quests separately from R11.'
    release_module = quests
    release_label = 'quests'

    def validate_feed(self, name, rows):
        if name in self.release_module.FEEDS.values():
            self.release_module.validate_rows(rows)

    def validate_stage(self, stage):
        pass

    def add_arguments(self, parser):
        parser.add_argument('archive', type=Path)

    def handle(self, *args, **options):
        quests = self.release_module
        archive = options['archive']
        with archive.open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != quests.ARCHIVE_SHA256:
                raise CommandError(f'Archive does not match the reviewed {self.release_label} handoff')
        if quests.ROOT.exists():
            raise CommandError(f'{self.release_label.title()} stage already exists; refusing overwrite')
        with tempfile.TemporaryDirectory(prefix='.cd-quests-', dir=quests.ROOT.parent) as temporary:
            stage = Path(temporary) / 'release'; stage.mkdir()
            with zipfile.ZipFile(archive) as bundle:
                names = bundle.namelist()
                if len(names) != len(set(names)) or len(names) > 30 or sum(i.file_size for i in bundle.infolist()) > 20_000_000:
                    raise CommandError('Quest archive exceeds bounds or contains duplicates')
                for info in bundle.infolist():
                    path = PurePosixPath(info.filename)
                    if path.is_absolute() or '..' in path.parts or '\\' in info.filename or stat.S_ISLNK(info.external_attr >> 16):
                        raise CommandError('Unsafe quest archive path')
                manifest_bytes = bundle.read('manifest.json'); manifest = json.loads(manifest_bytes)
                entries = {entry['path']: entry for entry in manifest['artifacts']}
                if manifest['build'] != '1.0.0.3479' or len(entries) != len(manifest['artifacts']) or set(names) != {*entries, 'manifest.json'}:
                    raise CommandError('Quest manifest membership/build mismatch')
                for name, expected in entries.items():
                    path = stage / name; path.parent.mkdir(parents=True, exist_ok=True)
                    with bundle.open(name) as source, path.open('xb') as destination:
                        shutil.copyfileobj(source, destination)
                    with path.open('rb') as stream:
                        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
                    if path.stat().st_size != expected['bytes'] or digest != expected['sha256']:
                        raise CommandError('Quest artifact integrity mismatch')
                    if expected['records'] is not None:
                        with path.open() as stream:
                            rows = [json.loads(line) for line in stream if line.strip()]
                        if len(rows) != expected['records']:
                            raise CommandError('Quest artifact count mismatch')
                        self.validate_feed(name, rows)
                (stage / 'manifest.json').write_bytes(manifest_bytes)
            baseline_path = wiki_data.ROOT / 'site/site-manifest.json'
            baseline_bytes = baseline_path.read_bytes()
            if hashlib.sha256(baseline_bytes).hexdigest() != wiki_data.MANIFEST_SHA256:
                raise CommandError('Installed baseline identity mismatch')
            coverage = json.loads((stage / 'review/coverage.json').read_text())
            hashes = {row['path']: row['sha256'] for row in json.loads(baseline_bytes)['artifacts']}
            if coverage['build'] != '1.0.0.3479' or coverage['base_revision'] != 'r11' or any(hashes.get(path) != digest for path, digest in coverage['input_sha256'].items()):
                raise CommandError('Quest handoff input does not match sealed R11')
            self.validate_stage(stage)
            receipt = {'archive_sha256': quests.ARCHIVE_SHA256, 'baseline_manifest_sha256': wiki_data.MANIFEST_SHA256,
                'manifest_sha256': hashlib.sha256(manifest_bytes).hexdigest(), 'artifacts_verified': len(entries),
                'consumer_code_executed': False}
            (stage / 'installation.json').write_text(json.dumps(receipt, indent=2))
            os.replace(stage, quests.ROOT)
        self.stdout.write(f'Verified {len(entries)} artifacts; staged {self.release_label} at {quests.ROOT}')
