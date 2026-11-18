"""Bounded, offline ERV PARAM decoder and checksum-verified derived readers.

Only the pinned schemas and the observed little-endian 0x85/0x07
layout are supported. Paramdex supplies layout, never ER/ERR row values.
This module has no HTTP entry point and accepts no remote schema URLs.
"""
import gzip
import hashlib
import json
import math
import re
import struct
from functools import lru_cache
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / 'runtime_data/elden_ring_vins'
SCHEMA_VERSION = 'questlog.erv-derived-param.v1'
PARAMDEX_COMMIT = 'ff7245e524329bc3eab00036723d2bd53384cedf'
SOURCE_ARCHIVE_SHA256 = '5413ca4ea5e7106eea3afd5dcf2cd1a14fad124cad5fa9b2f71474463b6a3898'
SCHEMAS = {
    'CharaInitParam': '13a8745d8198ed0484b995926e803e6a733672ff717ab8dd400ba4fa305936f8',
    'BaseChrSelectMenuParam': '3e2f8a2ffa30fabc30fae4f3dcc4b0bf84c88a36092f662df7c624b0d9032bb1',
    'NpcParam': '524812945dd990f10be73b8e50b721c1d95d89b3dda7248af59708b6f775f910',
    'EquipParamProtector': '97d2c82cfab93387cfef7a49de7f3f9bc01853b1d46e55b0beb5e2e94474c60c',
    'EquipParamAccessory': 'be2c7887c2ed9ee496617ef146033d2f4166346838f96be60dd8f962bf6a47ba',
    'EquipParamCustomWeapon': '4a054b744c8ccffb30e898f2b93ab3610c6bdfab48bcae8f8c2ac91fa3041c26',
}
FORMAT_SOURCE = {
    'repository': 'https://github.com/soulsmods/SoulsFormats',
    'commit': 'e25d1a5c3cda83b801fdefe00f4d2903892cc526',
    'PARAM.cs': '53987462d215165db30a2e451a9602be19c84558bb5eba6d2c6e6376c541c29a',
    'Row.cs': 'a757a9dc9309a3cb7bfbe49768c4474309a68da2fca0c95385c8680642544e29',
}
EXTRA_SCHEMAS = {
    'SwordArtsParam': '6c1d46c8c0c7e08632997d7d80affee2e8561a5e40e3e295a52a402ad4186eb4',
}


def schema_digest(table):
    digest = {**SCHEMAS, **EXTRA_SCHEMAS}.get(table)
    if digest is None:
        raise ValueError('Unsupported schema')
    return digest
_TYPES = {'s8': ('b', 1), 'u8': ('B', 1), 'dummy8': ('B', 1),
          's16': ('h', 2), 'u16': ('H', 2), 's32': ('i', 4),
          'u32': ('I', 4), 'f32': ('f', 4)}
_FIELD = re.compile(r'(\w+) (\w+)(?::(\d+)|\[(\d+)\])?(?: = .+)?\Z')


def sha256(raw):
    return hashlib.sha256(raw).hexdigest()


def encoded(value):
    return gzip.compress(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                    ensure_ascii=False, allow_nan=False).encode(), mtime=0)


def schema_url(table):
    if table not in SCHEMAS and table not in EXTRA_SCHEMAS:
        raise ValueError('Unsupported table')
    return f'https://raw.githubusercontent.com/soulsmods/Paramdex/{PARAMDEX_COMMIT}/ER/Defs/{table}.xml'


def compile_schema(table, raw):
    """Validate pinned XML, then compile exact byte and LSB-first bit offsets."""
    if len(raw) > 1024**2 or sha256(raw) != schema_digest(table):
        raise ValueError('Untrusted schema checksum')
    root = ET.fromstring(raw)
    if root.tag != 'PARAMDEF' or root.findtext('BigEndian') != 'False':
        raise ValueError('Unsupported schema')
    fields, offset, bit_used, bit_limit, bit_start = [], 0, 0, 0, 0
    names = set()
    for node in root.find('Fields'):
        match = _FIELD.fullmatch(node.attrib['Def'])
        if not match or set(node.attrib) != {'Def'}:
            raise ValueError('Unsupported field declaration/version gating')
        kind, name, bits, count = match.groups()
        if kind not in _TYPES or name in names:
            raise ValueError('Unsupported or duplicate field')
        names.add(name)
        fmt, size = _TYPES[kind]
        count = int(count or 1)
        if not 1 <= count <= 4096 or (count > 1 and kind not in ('dummy8', 'u8')):
            raise ValueError('Unsupported array')
        if bits is not None:
            bits = int(bits)
            limit = size * 8
            if kind == 'f32' or not 1 <= bits <= limit:
                raise ValueError('Invalid bit field')
            if bit_limit != limit or bit_used + bits > limit:
                bit_start, offset, bit_used, bit_limit = offset, offset + size, 0, limit
            fields.append((name, kind, bit_start, count, bit_used, bits))
            bit_used += bits
        else:
            bit_used = bit_limit = 0
            fields.append((name, kind, offset, count, None, None))
            offset += size * count
    return {'param_type': root.findtext('ParamType'),
            'data_version': int(root.findtext('DataVersion')), 'row_size': offset,
            'fields': fields}


def _cstring(raw, offset, encoding, floor):
    if not floor <= offset < len(raw):
        raise ValueError('String offset out of bounds')
    step = 2 if encoding == 'utf-16le' else 1
    for end in range(offset, min(len(raw) - step + 1, offset + 8192), step):
        if raw[end:end + step] == bytes(step):
            return raw[offset:end].decode(encoding, errors='strict')
    raise ValueError('Unterminated or overlong string')


def decode_param(table, raw, schema_raw):
    """Decode complete rows; reject incompatible versions, spans and sizes."""
    schema = compile_schema(table, schema_raw)
    if not 64 <= len(raw) <= 16 * 1024**2 or raw[44:48] != b'\x00\x85\x07\x00':
        raise ValueError('Unsupported PARAM format flags')
    strings, zero, unknown, version, count = struct.unpack_from('<IHhhH', raw)
    zero_type, type_offset = struct.unpack_from('<Iq', raw, 12)
    start, reserved = struct.unpack_from('<qq', raw, 48)
    if (zero or zero_type or reserved or any(raw[24:44]) or unknown not in (0, 1)
            or version != schema['data_version'] or not 1 <= count <= 50000
            or start != 64 + 24 * count
            or strings != start + count * schema['row_size']
            or not strings < len(raw)):
        raise ValueError('PARAM header/version/row size mismatch')
    if _cstring(raw, type_offset, 'ascii', strings) != schema['param_type']:
        raise ValueError('PARAM type mismatch')
    result, seen = [], set()
    source_sha = sha256(raw)
    for i in range(count):
        row_id, padding, offset, name_offset = struct.unpack_from('<iiqq', raw, 64 + i * 24)
        if padding or row_id in seen or offset != start + i * schema['row_size']:
            raise ValueError('Duplicate row or noncanonical/overlapping row offset')
        seen.add(row_id)
        name = '' if name_offset in (0, len(raw)) else _cstring(raw, name_offset, 'utf-16le', strings)
        fields = {}
        for field, kind, at, length, shift, bits in schema['fields']:
            fmt, size = _TYPES[kind]
            if bits is not None:
                value = int.from_bytes(raw[offset + at:offset + at + size], 'little')
                value = (value >> shift) & ((1 << bits) - 1)
                if kind.startswith('s') and value & (1 << (bits - 1)):
                    value -= 1 << bits
            elif kind == 'dummy8' or length > 1:
                value = list(raw[offset + at:offset + at + size * length])
            else:
                value = struct.unpack_from('<' + fmt, raw, offset + at)[0]
                if isinstance(value, float) and not math.isfinite(value):
                    raise ValueError('Nonfinite PARAM value')
            fields[field] = value
        result.append({'id': row_id, 'table': table, 'raw_name': name,
                       'name_status': 'raw_row_name' if name else 'unresolved',
                       'fields': fields, 'source_sha256': source_sha,
                       'schema_sha256': schema_digest(table)})
    return result, schema


def record_id(table, row_id):
    return f'erv:param:{table}:{row_id}'


def build_classes(tables):
    """Menu presence proves a menu entry, not runtime playability/localization."""
    startup = {r['id'] for r in tables['CharaInitParam']}
    result = []
    for row in tables['BaseChrSelectMenuParam']:
        f = row['fields']
        base, origin = f['chrInitParam'], f['originChrInitParam']
        result.append({'id': f"erv:class:{row['id']}", 'menu_id': row['id'],
                       'name': row['raw_name'] or f"Class menu {row['id']} (text {f['textId']})",
                       'name_status': row['name_status'], 'raw_name': row['raw_name'],
                       'text_id': f['textId'], 'chr_init_id': base, 'origin_chr_init_id': origin,
                       'chr_init_record_id': record_id('CharaInitParam', base) if base in startup else None,
                       'origin_chr_init_record_id': record_id('CharaInitParam', origin) if origin in startup else None,
                       'join_status': 'resolved' if base in startup and origin in startup else 'unresolved',
                       'disable_param_nt': f['disableParam_NT'],
                       'playability_status': 'unverified_menu_entry'})
    return result


def _read_pinned(path, digest, limit):
    if not re.fullmatch(r'[0-9a-f]{64}', digest) or path.stat().st_size > limit:
        raise ValueError('Invalid derived receipt or size')
    raw = path.read_bytes()
    if sha256(raw) != digest:
        raise ValueError('Derived checksum mismatch')
    # Limit decompression as well as the compressed file.
    import io
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
        decoded = stream.read(limit + 1)
    if len(decoded) > limit:
        raise ValueError('Derived decompression limit')
    return json.loads(decoded)


@lru_cache(maxsize=4)
def _index_document(path,digest):
    # Content-addressed, verified public data only. A pointer change selects a
    # new key; cached bytes cannot be replaced by unverified file modifications.
    return _read_pinned(path,digest,32 * 1024**2)


def _load_index(root):
    if root.resolve() == ROOT.resolve():
        # Bind supplemental data to the selected base product, not merely the
        # derived pointer. Import lazily; release() reads no projections.
        from app.elden_ring_vins.release import release
        if release()[1].get('archive_sha256') != SOURCE_ARCHIVE_SHA256:
            raise ValueError('Derived/base archive mismatch')
    pointer_path = root / 'derived-active.json'
    if pointer_path.stat().st_size > 4096:
        raise ValueError('Oversized derived pointer')
    pointer = json.loads(pointer_path.read_bytes())
    key = pointer['release_id']
    if not re.fullmatch(r'erv-decoded-v1-[0-9a-f]{64}', key):
        raise ValueError('Invalid derived release ID')
    path = root / 'derived' / key
    index = _index_document(path / 'index.json.gz', pointer['index_sha256'])
    if (index.get('schema') != SCHEMA_VERSION or index.get('game') != 'erv'
            or index.get('version') != '1.9.1' or index.get('release_id') != key
            or index.get('archive_sha256') != SOURCE_ARCHIVE_SHA256
            or pointer.get('archive_sha256') != SOURCE_ARCHIVE_SHA256
            or index.get('paramdex_commit') != PARAMDEX_COMMIT
            or set(index.get('tables', {})) != set(SCHEMAS)):
        raise ValueError('Derived identity mismatch')
    for table, digest in SCHEMAS.items():
        if index['tables'][table]['schema_sha256'] != digest:
            raise ValueError('Derived schema mismatch')
    return path, index


def derived_index(*, root=ROOT):
    return _load_index(Path(root))[1]


def class_rows(*, root=ROOT):
    return derived_index(root=root)['classes']


def decoded_row(table, row_id, *, root=ROOT):
    if table not in SCHEMAS or type(row_id) is not int:
        raise ValueError('Unsupported decoded row identity')
    path, index = _load_index(Path(root))
    receipt = index['tables'][table]['rows'].get(str(row_id))
    if receipt is None:
        return None
    key = record_id(table, row_id)
    row = _read_pinned(path / 'records' / (sha256(key.encode()) + '.json.gz'),
                       receipt['sha256'], 1024**2)
    if (row.get('table') != table or row.get('id') != row_id
            or row.get('schema_sha256') != SCHEMAS[table]
            or row.get('source_sha256') != index['tables'][table]['source_sha256']):
        raise ValueError('Derived row identity mismatch')
    return row
