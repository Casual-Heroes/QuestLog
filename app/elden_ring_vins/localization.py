"""Pinned Vins English text overlay; never a source of combat values or authority."""
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

from .param_decode import ROOT, SOURCE_ARCHIVE_SHA256

PAYLOAD = 'erv-1.9.1-localization-supplement.json'
PAYLOAD_SHA256 = '94da0bce0bd3dc698575466752d26975d0d844f05cd109b2fc97aefdd7d34321'
BANKS = {
    'item_dlc02.msgbnd.dcx': 'b9b762b1db856739442ee59088e65875f90868190d3faa0f5d1a8132da1621e8',
    'menu_dlc02.msgbnd.dcx': '1e7255bc98c0a34a08e289ceae9660eea4290fb8b4bdca0d5821b3315cba19ef',
}


def checked_payload(raw):
    if len(raw) > 100000 or hashlib.sha256(raw).hexdigest() != PAYLOAD_SHA256:
        raise ValueError('Vins localization checksum mismatch')
    data = json.loads(raw)
    if (data['schema'] != 'questlog.erv.localization-supplement.v1'
            or data['game'] != 'erv' or data['version'] != '1.9.1'
            or data['language'] != 'engus'
            or data['source_archive_sha256'] != SOURCE_ARCHIVE_SHA256):
        raise ValueError('Vins localization identity mismatch')
    return data


def validate_joins(data):
    from .param_decode import class_rows
    from .knowledge import starting_item_rows
    menus = {r['menu_id']: r for r in class_rows() if r['join_status'] == 'resolved'}
    texts = {r['menu_id']: r for r in data['classes']}
    if len(texts) != 15 or len(data['classes']) != 15 or set(texts) != set(menus):
        raise ValueError('Localization class set mismatch')
    for identity, row in texts.items():
        if (row['startup_id'] != menus[identity]['chr_init_id']
                or row['text_id'] != menus[identity]['text_id']):
            raise ValueError('Localization class source join mismatch')
    expected = {(category, r['id']) for category in ('weapons', 'armor', 'talismans')
                for r in starting_item_rows(category)}
    supplied = {(r['category'], r['id']) for r in data['promoted_starting_equipment']}
    if len(supplied) != 28 or len(data['promoted_starting_equipment']) != 28 or supplied != expected:
        raise ValueError('Localization equipment set mismatch')


def install(archive, *, bank_dir=None, root=ROOT, activate=False):
    """No extraction, database writes, network, or service control."""
    if Path(archive).stat().st_size > 1024 * 1024:
        raise ValueError('Oversized localization archive')
    with ZipFile(archive) as source:
        names = [i.filename for i in source.infolist()]
        base_members = {PAYLOAD, 'manifest.json', 'README.md', 'SERVER_INTEGRATION.md'}
        bank_members = {'source/mod/msg/engus/' + name for name in BANKS}
        if (len(names) != len(set(names))
                or set(names) not in (base_members, base_members | bank_members)
                or any(i.file_size > (1024**2 if i.filename in bank_members else 100000)
                       for i in source.infolist())):
            raise ValueError('Unexpected localization archive members')
        manifest = json.loads(source.read('manifest.json'))
        entries = manifest['members']
        if (manifest.get('game') != 'erv' or manifest.get('version') != '1.9.1'
                or len(entries) != len(names) - 1
                or {e['path'] for e in entries} != set(names) - {'manifest.json'}):
            raise ValueError('Invalid localization manifest')
        for entry in entries:
            raw = source.read(entry['path'])
            if len(raw) != entry['size'] or hashlib.sha256(raw).hexdigest() != entry['sha256']:
                raise ValueError('Localization member checksum mismatch')
        raw = source.read(PAYLOAD)
        packed_banks = {name: source.read('source/mod/msg/engus/' + name)
                        for name in BANKS if 'source/mod/msg/engus/' + name in names}
    data = checked_payload(raw)
    validate_joins(data)
    verified = []
    for name, digest in BANKS.items():
        if name in packed_banks:
            if hashlib.sha256(packed_banks[name]).hexdigest() != digest:
                raise ValueError('Source bank checksum mismatch: ' + name)
            verified.append(name)
            continue
        if bank_dir is None:
            continue
        folder = Path(bank_dir).resolve()
        candidates = [folder / name, folder / 'mod/msg/engus' / name]
        found = next((p for p in candidates if p.is_file()), None)
        if found is None:
            continue
        if not found.resolve().is_relative_to(folder) or found.stat().st_size > 256 * 1024**2:
            raise ValueError('Unsafe source bank')
        with found.open('rb') as stream:
            actual = hashlib.file_digest(stream, 'sha256').hexdigest()
        if actual != digest:
            raise ValueError('Source bank checksum mismatch: ' + name)
        verified.append(name)
    missing = sorted(set(BANKS) - set(verified))
    if activate and missing:
        raise ValueError('Activation requires verified source banks: ' + ', '.join(missing))
    parent = Path(root) / 'localizations'
    parent.mkdir(parents=True, exist_ok=True)
    target = parent / (PAYLOAD_SHA256 + '.json')
    if target.exists():
        checked_payload(target.read_bytes())
    else:
        with target.open('xb') as stream:
            stream.write(raw)
    if activate:
        import os
        import tempfile
        receipt = {'payload_sha256': PAYLOAD_SHA256, 'verified_banks': BANKS}
        with tempfile.NamedTemporaryFile(mode='w', dir=root, delete=False) as stream:
            json.dump(receipt, stream)
            # Public game-data receipt, readable like the other release pointers.
            os.fchmod(stream.fileno(), 0o644)
            temporary = stream.name
        os.replace(temporary, Path(root) / 'localization-active.json')
    return {'status': 'activated' if activate else 'staged', 'classes': 15,
            'equipment': 28, 'missing_source_banks': missing, 'payload_sha256': PAYLOAD_SHA256}


def active(root=ROOT):
    pointer = Path(root) / 'localization-active.json'
    if not pointer.exists():
        return None
    if pointer.stat().st_size > 4096:
        raise ValueError('Oversized localization receipt')
    receipt = json.loads(pointer.read_bytes())
    if receipt != {'payload_sha256': PAYLOAD_SHA256, 'verified_banks': BANKS}:
        raise ValueError('Unverified localization activation receipt')
    path = Path(root) / 'localizations' / (PAYLOAD_SHA256 + '.json')
    if path.stat().st_size > 100000:
        raise ValueError('Oversized localization payload')
    return checked_payload(path.read_bytes())


def class_text(identity):
    data = active()
    return next((r for r in data['classes'] if r['menu_id'] == identity), None) if data else None


def item_text(category, identity):
    data = active()
    return next((r for r in data['promoted_starting_equipment']
                 if r['category'] == category and r['id'] == identity), None) if data else None


def localize_item(row):
    text = item_text(row['type'], row['id'])
    if text is None:
        return row
    return {**row, 'raw_regulation_label': row['name'], 'name': text['localized_name'],
            'description': text['localized_description'] or text['localized_summary'] or row['description'],
            'effect_description': text['localized_summary'], 'lore_description': text['localized_description'],
            'name_status': 'verified_localized', 'localization': text}
