"""Install manifest-verified Vins assets/calculator data, without executing it."""
import gzip
import hashlib
import json
import os
import sqlite3
import stat
import tempfile
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

from django.core.management.base import BaseCommand, CommandError
from app.elden_ring_vins.release import ROOT, release
from app.elden_ring_vins.supplements import BANKS


class Command(BaseCommand):
    help = 'Stage a validated Vins supplement; does not activate calculations or restart services.'

    def add_arguments(self, parser):
        parser.add_argument('kind', choices=('calculator', 'asset_contract'))
        parser.add_argument('archive')

    def handle(self, *args, **options):
        kind = options['kind']
        archive = Path(options['archive'])
        with archive.open('rb') as source:
            digest = hashlib.file_digest(source, 'sha256').hexdigest()
        key = kind + '-' + digest[:12]
        parent = ROOT / 'supplements'
        parent.mkdir(parents=True, exist_ok=True)
        target = parent / key
        if target.exists():
            raise CommandError('Supplement exists; refusing overwrite')
        base_path, base_index = release()
        base_manifest = json.loads((base_path / 'manifest.json').read_text())
        source_digests = {PurePosixPath(entry['path']).name: entry['sha256'] for entry in base_manifest['files']}
        metadata = {'game': 'erv', 'version': '1.9.1', 'kind': kind,
                    'archive_sha256': digest, 'base_archive_sha256': base_index['archive_sha256'],
                    'documents': {}, 'banks': {}}
        with tempfile.TemporaryDirectory(prefix='stage-', dir=parent) as directory:
            stage = Path(directory)
            with ZipFile(archive) as z:
                infos = z.infolist()
                prefix = 'erv_1_9_1_' + kind + '_handoff/'
                names = [entry.filename for entry in infos]
                if len(names) != len(set(names)) or len(names) > 32 or sum(i.file_size for i in infos) > 300 * 1024**2:
                    raise CommandError('Unsafe archive bounds or duplicate entries')
                for entry in infos:
                    path = PurePosixPath(entry.filename)
                    if path.is_absolute() or '..' in path.parts or '\\' in entry.filename or not entry.filename.startswith(prefix) or stat.S_ISLNK(entry.external_attr >> 16) or entry.file_size > 160 * 1024**2:
                        raise CommandError('Unsafe archive member')
                manifest = json.loads(z.read(prefix + 'release_manifest.json'))
                schema = 'questlog.erv-' + ('calculator' if kind == 'calculator' else 'asset-contract') + '-release.v1'
                if manifest.get('schema') != schema or manifest.get('game') != 'erv' or manifest.get('version') != '1.9.1':
                    raise CommandError('Wrong supplement identity')
                entries = manifest['files']
                if len(entries) != manifest['file_count'] or len(entries) != len(names) - 1:
                    raise CommandError('Incomplete supplement manifest')
                expected = {prefix + entry['path'] for entry in entries}
                if len(expected) != len(entries) or set(names) != expected | {prefix + 'release_manifest.json'}:
                    raise CommandError('Unmanifested or duplicate supplement member')
                for entry in entries:
                    raw = z.read(prefix + entry['path'])
                    if len(raw) != entry['bytes'] or hashlib.sha256(raw).hexdigest() != entry['sha256']:
                        raise CommandError('Supplement checksum mismatch')
                validation = json.loads(z.read(prefix + 'validation.json'))
                checks = validation.get('checks') or {}
                if validation.get('status') != 'PASS' or validation.get('failed_checks') or not checks or any((v.get('pass') is not True if isinstance(v, dict) else v is not True) for v in checks.values()):
                    raise CommandError('Supplement validation failed')
                calculator_manifest = json.loads(z.read(prefix + 'manifest.json')) if kind == 'calculator' else None
                if calculator_manifest and {r['table'] for r in calculator_manifest['tables']} != BANKS:
                    raise CommandError('Incomplete calculator banks')
                with sqlite3.connect(stage / 'banks.sqlite3') as db:
                    db.execute('CREATE TABLE rows (bank TEXT NOT NULL, id INTEGER NOT NULL, payload BLOB NOT NULL, sha256 TEXT NOT NULL, PRIMARY KEY(bank,id))')
                    for entry in entries:
                        name = entry['path']
                        if not name.endswith('.json'):
                            continue
                        document = json.loads(z.read(prefix + name))
                        bank = name[:-5]
                        if kind == 'calculator' and bank in BANKS:
                            receipt = next(r for r in calculator_manifest['tables'] if r['table'] == bank)
                            if len(document.get('rows') or []) > 50000:
                                raise CommandError('Decoded bank exceeds the row limit')
                            if document.get('game') != 'erv' or document.get('version') != '1.9.1' or document.get('table') != bank or document['row_count'] != len(document['rows']) or receipt['rows'] != len(document['rows']) or source_digests.get(bank + '.param') != receipt['source_sha256'] or receipt['sha256'] != entry['sha256']:
                                raise CommandError('Decoded bank is not the installed Vins source')
                            for row in document['rows']:
                                if type(row.get('id')) is not int or not isinstance(row.get('fields'), dict):
                                    raise CommandError('Invalid decoded row identity or fields')
                                raw = gzip.compress(json.dumps(row, separators=(',', ':'), allow_nan=False).encode(), mtime=0)
                                db.execute('INSERT INTO rows VALUES (?,?,?,?)', (bank, row['id'], raw, hashlib.sha256(raw).hexdigest()))
                            metadata['banks'][bank] = {'count': len(document['rows']), 'source_sha256': receipt['source_sha256']}
                        else:
                            if isinstance(document, dict) and ('game' in document or 'version' in document) and (document.get('game') != 'erv' or document.get('version') != '1.9.1'):
                                raise CommandError('Cross-game supplement document')
                            raw = gzip.compress(json.dumps(document, separators=(',', ':'), allow_nan=False).encode(), mtime=0)
                            (stage / name.replace('.json', '.json.gz')).write_bytes(raw)
                            metadata['documents'][bank] = hashlib.sha256(raw).hexdigest()
                raw = json.dumps(metadata, sort_keys=True, separators=(',', ':')).encode()
                (stage / 'metadata.json').write_bytes(raw)
            stage.chmod(0o755)
            os.replace(stage, target)
        pointer = {'release_id': key, 'metadata_sha256': hashlib.sha256(raw).hexdigest()}
        with tempfile.NamedTemporaryFile(mode='w', dir=ROOT, delete=False) as stream:
            json.dump(pointer, stream)
            os.fchmod(stream.fileno(), 0o644)
            temporary = stream.name
        os.replace(temporary, ROOT / (kind + '-active.json'))
        self.stdout.write(json.dumps({'installed': key, 'archive_sha256': digest, 'source_bound_to': metadata['base_archive_sha256'], 'banks': metadata['banks'], 'calculators_enabled': False, 'services_restarted': False}))
