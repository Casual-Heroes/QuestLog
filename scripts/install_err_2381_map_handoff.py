#!/usr/bin/env python3
"""Verify/stage the complete handoff and build only the ERR weapon/map catalog.

Does not promote calculation versions, change ER, run supplied code, or unpack
the 1.76 GB regulation data onto the root filesystem. Compressed originals and
a review receipt remain available for the separately verified combat upgrade.
"""

import argparse
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import shutil
import tempfile
import zipfile

from scripts.build_er_err_weapon_site_release import _compact_record, _write_release

VERSION = '2.3.8.1'
RELEASE_ID = 'err-2.3.8.1-map-site-v1'
REGULATION_ARCHIVE = 'er_1_17_3_err_2_3_8_1_regulation_site_handoff.zip'
WEAPON_ARCHIVE = 'er_1_17_3_err_2_3_8_1_weapon_site_handoff.zip'
REGULATION_SHA256 = '7b8f16f6b92232fa31f3760c03f9ecb0c2d33becf3c8da3dcad3856290fc2a67'
WEAPON_SHA256 = 'f52eb814c5b86cfe56b264c54dcdb1e6280d7da5ab82cfbc7842825632460f46'
ROOT = Path(__file__).resolve().parents[1]


def _json(bundle, name):
    return json.loads(bundle.read(name).decode('utf-8-sig'))


def _members(bundle, maximum):
    names = bundle.namelist()
    if len(names) != len(set(names)) or sum(i.file_size for i in bundle.infolist()) > maximum:
        raise ValueError('Duplicate ZIP members or expansion limit exceeded')
    for info in bundle.infolist():
        path = PurePosixPath(info.filename)
        if (path.is_absolute() or '..' in path.parts or '\\' in info.filename
                or info.external_attr >> 16 & 0o170000 == 0o120000
                or info.file_size > 512 * 1024 * 1024
                or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
            raise ValueError('Unsafe or oversized ZIP member')


def _manifest(bundle):
    manifest = _json(bundle, 'manifest.json')
    entries = manifest.get('files') or []
    paths = [entry['path'] for entry in entries]
    if len(paths) != len(set(paths)) or set(paths) | {'manifest.json'} != set(bundle.namelist()):
        raise ValueError('Manifest does not cover each member exactly once')
    for entry in entries:
        digest = hashlib.sha256()
        count = 0
        with bundle.open(entry['path']) as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b''):
                count += len(chunk)
                digest.update(chunk)
        if count != entry['bytes'] or digest.hexdigest() != entry['sha256']:
            raise ValueError('Member checksum/size mismatch: ' + entry['path'])
    return manifest


def verify(archive):
    with zipfile.ZipFile(archive) as outer:
        _members(outer, 64 * 1024 * 1024)
        manifest = _manifest(outer)
        if (manifest.get('schema') != 'questlog.err.2_3_8_1.map_site_handoff.v1'
                or manifest.get('version') != VERSION or manifest.get('baseline') != '2.3.7.1'
                or manifest.get('validation', {}).get('status') != 'pass'):
            raise ValueError('Unexpected or unverified outer release')
        delta = _json(outer, 'map_delta.json')
        if (delta.get('version') != VERSION or delta.get('game') != 'elden-ring-reforged'
                or delta.get('source_scope') != 'regulation_only'
                or any(delta.get(field) is not False for field in (
                    'geometry_changed', 'coordinates_changed', 'static_map_lots_changed',
                    'armor_locations_changed', 'talisman_locations_changed'))):
            raise ValueError('Unsupported map/geometry scope')
        changes = {row['stable_id']: row for row in delta['weapon_acquisition_changes']}
        if set(changes) != {'err:weapon:30080000', 'err:weapon:30120000'}:
            raise ValueError('Unexpected map acquisition changes')
        regulation = outer.read(REGULATION_ARCHIVE)
        weapons = outer.read(WEAPON_ARCHIVE)
        if hashlib.sha256(regulation).hexdigest() != REGULATION_SHA256 or hashlib.sha256(weapons).hexdigest() != WEAPON_SHA256:
            raise ValueError('Unapproved nested archive')
    with zipfile.ZipFile(io.BytesIO(regulation)) as bundle:
        _members(bundle, 2 * 1024**3)
        _manifest(bundle)
        handoff, validation = _json(bundle, 'handoff.json'), _json(bundle, 'validation.json')
        if (handoff.get('scope') != 'regulation_only' or handoff.get('release_status') != 'site_ready'
                or validation.get('pass') is not True):
            raise ValueError('Regulation validation failed')
        games = {row['game']: row for row in handoff['games']}
        if games['err']['version'] != VERSION or games['err']['baseline'] != '2.3.7.1':
            raise ValueError('Unexpected ERR regulation versions')
        if games['err']['coverage']['current_table_count'] != 194 or len(games['err']['exports']) != 32:
            raise ValueError('Incomplete ERR category inventory')
        changed_tables = games['err']['coverage']['changed_binary_tables']
        if len(changed_tables) != 18 or set(changed_tables) != {row['param'] for row in games['err']['decoded_deltas']}:
            raise ValueError('Incomplete changed-table semantic coverage')
        deltas = {name: _json(bundle, 'delta/err/' + name + '.json') for name in changed_tables}
    with zipfile.ZipFile(io.BytesIO(weapons)) as bundle:
        _members(bundle, 128 * 1024 * 1024)
        weapon_manifest = _manifest(bundle)
        if (weapon_manifest.get('schema') != 'questlog.weapon-site-handoff.v1'
                or weapon_manifest.get('validation', {}).get('status') != 'pass'
                or weapon_manifest.get('validation', {}).get('unresolved_records') != 0):
            raise ValueError('Weapon catalog failed release validation')
        member = 'err_2_3_8_1_weapon_exact_locations.json'
        source = _json(bundle, member)
        if (source.get('schema') != 'questlog.weapon-exact-locations.v1' or source.get('game') != 'err'
                or source.get('version') != VERSION or len(source.get('records', [])) != 602):
            raise ValueError('Unexpected ERR weapon records')
        records = [_compact_record(row) for row in source['records']]
        if len({r['stable_id'] for r in records}) != 602:
            raise ValueError('Duplicate stable weapon identities')
        member_digest = next(row['sha256'] for row in weapon_manifest['files'] if row['path'] == member)
    summary = {
        'records': len(records), 'armaments': sum(r['category'] == 'weapon' for r in records),
        'ammunition': sum(r['category'] == 'ammunition' for r in records),
        'with_exact_location': sum(bool(r['exact_locations']) for r in records),
        'with_dynamic_event_map': sum(bool(r['map_area_locations']) for r in records),
        'classified_without_exact_location': sum(not r['exact_locations'] for r in records),
        'exact_location_instances': sum(len(r['exact_locations']) for r in records),
    }
    if (summary['armaments'], summary['ammunition']) != (543, 59):
        raise ValueError('Weapon/ammunition classification changed unexpectedly')
    result = {'schema': 'questlog.weapon-site-release.v1', 'game': 'err', 'version': VERSION,
              'source_archive_sha256': WEAPON_SHA256, 'source_member_sha256': member_digest,
              'source_summary': source.get('summary') or {}, 'release_summary': summary, 'records': records}
    report = {'schema': 'questlog.err-map-installation.v1', 'version': VERSION, 'release_id': RELEASE_ID,
              'source_archive_sha256': hashlib.sha256(Path(archive).read_bytes()).hexdigest(),
              'regulation_archive_sha256': REGULATION_SHA256, 'weapon_archive_sha256': WEAPON_SHA256,
              'weapon_summary': summary, 'map_delta': delta,
              'regulation_status': 'validated_and_staged_not_calculator_promoted',
              'er_status': 'not_imported_or_modified', 'changed_tables': changed_tables,
              'calculation_review': {name: {'changed': value['changed'], 'added': value['added'],
                                           'removed': value['removed']} for name, value in deltas.items()}}
    return result, report, regulation, weapons


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('--install', action='store_true')
    args = parser.parse_args()
    payload, report, regulation, weapons = verify(args.archive)
    if not args.install:
        print(json.dumps({k: v for k, v in report.items() if k != 'calculation_review'}, indent=2))
        return
    parent = ROOT / 'app/runtime_data/err_map_site/releases'
    parent.mkdir(parents=True, exist_ok=True)
    target = parent / RELEASE_ID
    if target.exists():
        raise ValueError('Immutable ERR map release already exists')
    stage = Path(tempfile.mkdtemp(prefix='.err-2381-', dir=parent))
    try:
        (stage / REGULATION_ARCHIVE).write_bytes(regulation)
        (stage / WEAPON_ARCHIVE).write_bytes(weapons)
        _write_release(stage / 'err_weapon_site_v2_3_8_1.json.gz', payload)
        report['catalog_sha256'] = hashlib.sha256((stage / 'err_weapon_site_v2_3_8_1.json.gz').read_bytes()).hexdigest()
        (stage / 'receipt.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        stage.chmod(0o755)
        for file in stage.iterdir():
            file.chmod(0o644)
        stage.rename(target)
        stage = None
        print('Installed immutable ERR weapon/map release:', target)
        print('Catalog SHA-256:', report['catalog_sha256'])
        print('Regulation: validated/staged only; no calculator version changed.')
    finally:
        if stage is not None and stage.exists():
            shutil.rmtree(stage)


if __name__ == '__main__':
    main()
