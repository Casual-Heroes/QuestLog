"""Install isolated, immutable decoded records from the pinned Vins archive."""
import hashlib
import json
import os
import stat
import tempfile
from pathlib import Path, PurePosixPath
from zipfile import BadZipFile, ZipFile

from django.core.management.base import BaseCommand, CommandError

from app.elden_ring_vins.param_decode import (
    ROOT, SCHEMAS, SCHEMA_VERSION, PARAMDEX_COMMIT, SOURCE_ARCHIVE_SHA256,
    FORMAT_SOURCE, build_classes, decode_param, encoded, record_id, schema_url, sha256,
)

PREFIX = 'erv_1_9_1_site_handoff/'


def install_decoded(archive, schema_dir, *, root=ROOT, activate=False):
    """Offline installer. XMLs must be named <table>.xml and match code pins.

    Hash and decode through the same open archive descriptor. Never extract
    archive paths, write the original release, touch a database, or restart.
    """
    root, schema_dir = Path(root), Path(schema_dir)
    tables, receipts, schemas = {}, {}, {}
    entities={};entity_receipt={}
    with Path(archive).open('rb') as source:
        if hashlib.file_digest(source, 'sha256').hexdigest() != SOURCE_ARCHIVE_SHA256:
            raise ValueError('Archive checksum does not match pinned Vins handoff')
        source.seek(0)
        with ZipFile(source) as z:
            infos = z.infolist()
            names = [i.filename for i in infos]
            if (len(names) != len(set(names)) or len(names) > 15000
                    or sum(i.file_size for i in infos) > 1024**3):
                raise ValueError('Unsafe archive bounds or duplicate members')
            for info in infos:
                path = PurePosixPath(info.filename)
                if (path.is_absolute() or '..' in path.parts or '\\' in info.filename
                        or not info.filename.startswith(PREFIX)
                        or stat.S_ISLNK(info.external_attr >> 16)
                        or info.file_size > 100 * 1024**2):
                    raise ValueError('Unsafe archive member')
            manifest = json.loads(z.read(PREFIX + 'manifest.json'))
            validation = json.loads(z.read(PREFIX + 'validation.json'))
            if (manifest.get('schema') != 'questlog.erv-release-manifest.v1'
                    or manifest.get('game') != 'erv' or manifest.get('version') != '1.9.1'
                    or manifest.get('validation_status') != 'PASS'
                    or validation.get('status') != 'PASS' or validation.get('failed_checks')):
                raise ValueError('Invalid archive identity/validation')
            entries = {e['path']: e for e in manifest['files']}
            if (len(entries) != len(manifest['files']) or len(entries) != manifest['file_count']
                    or set(names) != {PREFIX + p for p in entries} | {PREFIX + 'manifest.json'}):
                raise ValueError('Incomplete archive manifest')
            for table in SCHEMAS:
                schema_path = schema_dir / (table + '.xml')
                if schema_path.stat().st_size > 1024**2:
                    raise ValueError('Oversized schema')
                schemas[table] = schema_path.read_bytes()
                member = 'source/regulation-bin-v.1.9.1/' + table + '.param'
                raw = z.read(PREFIX + member)
                entry = entries[member]
                if len(raw) != entry['bytes'] or sha256(raw) != entry['sha256']:
                    raise ValueError('Raw PARAM manifest mismatch')
                tables[table], schema = decode_param(table, raw, schemas[table])
                receipts[table] = {
                    'source_member': member, 'source_sha256': sha256(raw),
                    'schema_sha256': SCHEMAS[table], 'schema_url': schema_url(table),
                    'param_type': schema['param_type'], 'data_version': schema['data_version'],
                    'row_size': schema['row_size'], 'count': len(tables[table]), 'rows': {},
                }
            member='evidence/effective_entities.json'
            raw=z.read(PREFIX+member);entry=entries[member]
            if len(raw)!=entry['bytes'] or sha256(raw)!=entry['sha256']:
                raise ValueError('Entity evidence checksum mismatch')
            entity_data=json.loads(raw)
            if entity_data.get('schema')!='questlog.effective_map_entity_index.v1' or entity_data.get('game')!='elden_ring_vins':
                raise ValueError('Entity evidence identity mismatch')
            npc_ids={r['id'] for r in tables['NpcParam']}
            for identity,candidates in entity_data['entities'].items():
                # Only an unambiguous explicit source Enemy actor can resolve a
                # runtime reference. Do not choose between duplicated IDs.
                if len(candidates)!=1:continue
                actor=candidates[0]
                if (actor.get('part_type')=='Enemy' and actor.get('npc_param_id') in npc_ids
                        and str(actor.get('entity_id'))==identity):
                    entities[identity]={k:actor[k] for k in ('entity_id','npc_param_id','map_id','source_file','source_sha256','source_layer')}
            entity_receipt={'source_member':member,'source_sha256':sha256(raw),'unique_enemy_joins':len(entities)}
    identity = {'schema': SCHEMA_VERSION, 'archive_sha256': SOURCE_ARCHIVE_SHA256,
                'paramdex_commit': PARAMDEX_COMMIT, 'schemas': SCHEMAS,
                'decoder_sha256': sha256(Path(__file__).parents[2].joinpath('elden_ring_vins/param_decode.py').read_bytes()),
                'installer_sha256': sha256(Path(__file__).read_bytes())}
    key = 'erv-decoded-v1-' + sha256(json.dumps(identity, sort_keys=True).encode())
    parent = root / 'derived'
    parent.mkdir(parents=True, exist_ok=True)
    target = parent / key
    if target.exists():
        raise ValueError('Derived release exists; refusing overwrite')
    with tempfile.TemporaryDirectory(prefix='decode-stage-', dir=parent) as directory:
        stage = Path(directory)
        (stage / 'records').mkdir()
        (stage / 'schemas').mkdir()
        for table, rows in tables.items():
            (stage / 'schemas' / (table + '.xml')).write_bytes(schemas[table])
            for row in rows:
                stable_id = record_id(table, row['id'])
                raw = encoded(row)
                (stage / 'records' / (sha256(stable_id.encode()) + '.json.gz')).write_bytes(raw)
                receipts[table]['rows'][str(row['id'])] = {'record_id': stable_id, 'sha256': sha256(raw)}
        index = {**identity, 'game': 'erv', 'version': '1.9.1', 'release_id': key,
                 'format_source': FORMAT_SOURCE, 'tables': receipts,
                 'entities':entities,'entity_evidence':entity_receipt,
                 'classes': build_classes(tables),
                 'labels': {'verified_localized': False, 'reason': 'No localized class text bank in pinned handoff'},
                 'capabilities': {'reference': True, 'calculations': False, 'runtime_playability_verified': False}}
        raw = encoded(index)
        (stage / 'index.json.gz').write_bytes(raw)
        # Logical immutability: new content-addressed directories only. Readers
        # verify bytes; reinstallation never overwrites an existing directory.
        stage.chmod(0o755)
        os.rename(stage, target)
    pointer = {'release_id': key, 'archive_sha256': SOURCE_ARCHIVE_SHA256, 'index_sha256': sha256(raw)}
    if activate:
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode='w', dir=root, prefix='derived-pointer-', delete=False) as stream:
                temporary = stream.name
                json.dump(pointer, stream, sort_keys=True)
                stream.flush()
                os.fsync(stream.fileno())
                os.fchmod(stream.fileno(), 0o644)
            os.replace(temporary, root / 'derived-active.json')
        finally:
            if temporary and os.path.exists(temporary):
                os.unlink(temporary)
    return {**pointer, 'activated': activate, 'counts': {t: len(r) for t, r in tables.items()},
            'classes': len(index['classes']), 'database_writes': False, 'services_restarted': False}


class Command(BaseCommand):
    help = 'Decode pinned Vins raw PARAMs into a separate derived release; no database writes.'

    def add_arguments(self, parser):
        parser.add_argument('archive')
        parser.add_argument('--schema-dir', required=True,
                            help='Offline directory containing checksum-pinned <table>.xml schemas')
        parser.add_argument('--activate', action='store_true', help='Atomically update derived-active.json only')

    def handle(self, *args, **options):
        try:
            result = install_decoded(options['archive'], options['schema_dir'], activate=options['activate'])
        except (ValueError, OSError, KeyError, BadZipFile) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(result, sort_keys=True))
