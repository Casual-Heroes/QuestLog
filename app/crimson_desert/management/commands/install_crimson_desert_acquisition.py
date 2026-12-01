"""Verify and stage the additive review without running supplied Python files."""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import tempfile
import zipfile

from django.core.management.base import BaseCommand, CommandError
from app.crimson_desert import acquisition, wiki_data
from app.crimson_desert.player_release import player_release


class Command(BaseCommand):
    help = 'Verify and stage the pinned R11 acquisition additions (no SQL or restart).'

    def add_arguments(self, parser):
        parser.add_argument('archive', type=Path)

    def handle(self, *args, **options):
        archive = options['archive']
        with archive.open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != acquisition.ARCHIVE_SHA256:
                raise CommandError('Archive does not match the reviewed acquisition package')
        target = acquisition.ROOT
        if target.exists():
            raise CommandError('Acquisition staging directory already exists; will not overwrite it')
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='.cd-acquisition-', dir=target.parent) as temporary:
            stage = Path(temporary) / 'release'; stage.mkdir()
            with zipfile.ZipFile(archive) as bundle:
                names = bundle.namelist()
                if len(names) != len(set(names)) or len(names) > 30 or sum(i.file_size for i in bundle.infolist()) > 500_000_000:
                    raise CommandError('Invalid archive bounds or duplicate paths')
                for info in bundle.infolist():
                    path = PurePosixPath(info.filename)
                    if path.is_absolute() or len(path.parts) != 1 or '..' in path.parts or '\\' in info.filename or stat.S_ISLNK(info.external_attr >> 16):
                        raise CommandError('Unsafe archive member')
                manifest_bytes = bundle.read('manifest.json')
                manifest = json.loads(manifest_bytes)
                if manifest['build'] != '1.0.0.3479' or manifest['base_revision'] != 'r11':
                    raise CommandError('Wrong acquisition baseline')
                artifacts = {r['path']: r for r in manifest['artifacts']}
                if len(artifacts) != len(manifest['artifacts']) or set(names) != {*artifacts, 'manifest.json'}:
                    raise CommandError('Archive manifest membership mismatch')
                for name, expected in artifacts.items():
                    destination = stage / name
                    with bundle.open(name) as source, destination.open('xb') as output:
                        shutil.copyfileobj(source, output)
                    with destination.open('rb') as stream:
                        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
                    if destination.stat().st_size != expected['bytes'] or digest != expected['sha256']:
                        raise CommandError('Artifact integrity mismatch: ' + name)
                    if expected['records'] is not None:
                        with destination.open() as stream:
                            count = sum(1 for line in stream if line.strip() and json.loads(line) is not None)
                        if count != expected['records']:
                            raise CommandError('Artifact record count mismatch: ' + name)
                (stage / 'manifest.json').write_bytes(manifest_bytes)
            coverage = json.loads((stage / 'acquisition-coverage.json').read_text())
            baseline_path = wiki_data.ROOT / 'site/site-manifest.json'
            if hashlib.sha256(baseline_path.read_bytes()).hexdigest() != coverage['base_manifest_sha256'] or coverage['base_manifest_sha256'] != wiki_data.MANIFEST_SHA256:
                raise CommandError('Installed baseline does not match the acquisition review')
            baseline = json.loads(baseline_path.read_text())
            hashes = {r['path']: r['sha256'] for r in baseline['artifacts']}
            if any(hashes.get(path) != digest for path, digest in coverage['input_sha256'].items()):
                raise CommandError('Acquisition review input differs from the sealed release')
            def rows(name):
                with (stage / name).open() as stream:
                    return [json.loads(line) for line in stream if line.strip()]
            equipment = acquisition.validate_equipment(list(player_release().catalog()), rows('player-equipment-acquisition.jsonl'))
            items = {}
            for row in rows('wiki-item-acquisition.jsonl'):
                key = row['variant_id']
                if key in items:
                    raise CommandError('Duplicate item acquisition identity')
                # This feed supplements existing item pages, never creates them.
                if row.get('default_equipment_visibility') is False:
                    continue
                items[key] = {'acquisition': row.get('acquisition') or [],
                    'acquisition_routes': acquisition.public_routes(row.get('acquisition_routes') or []),
                    'initial_crafting_recipes': []}
            for key, row in equipment.items():
                items[key] = {'acquisition': row['acquisition'],
                    'acquisition_routes': acquisition.public_routes(row['acquisition_routes']),
                    'initial_crafting_recipes': acquisition.public_routes(row['initial_crafting_recipes'])}
            path = stage / 'player-acquisition.json'
            path.write_text(json.dumps({'coverage': coverage, 'items': items}, ensure_ascii=False, separators=(',', ':')))
            receipt = {'archive_sha256': acquisition.ARCHIVE_SHA256,
                'baseline_manifest_sha256': wiki_data.MANIFEST_SHA256,
                'projection_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                'artifacts_verified': len(artifacts), 'consumer_code_executed': False}
            (stage / 'installation.json').write_text(json.dumps(receipt, indent=2))
            os.replace(stage, target)
        self.stdout.write(f'Verified {len(artifacts)} artifacts; preserved {len(equipment)} equipment entries. Staged: {target}')
