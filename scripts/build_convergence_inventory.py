#!/usr/bin/env python3
"""Inventory a local Convergence regulation without guessing its mod version."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess
import zlib

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

FORMAT_REVISION = '9c0da6b0721372b34f36b4be503ec020dca1043a'


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def read_container(raw, reference):
    match = re.search(r'erRegulationKey\s*=\s*ParseHexString\("([0-9A-Fa-f ]+)"\)', reference)
    if not match or len(bytes.fromhex(match[1])) != 32 or len(raw) < 32 or len(raw) % 16:
        raise ValueError('Unsupported regulation container or decoder reference')
    decoder = Cipher(algorithms.AES(bytes.fromhex(match[1])), modes.CBC(raw[:16])).decryptor()
    plain = decoder.update(raw[16:]) + decoder.finalize()
    if plain[:4] != b'DCX\0' or plain[24:28] != b'DCS\0' or plain[68:76] != b'DCA\0\0\0\0\x08':
        raise ValueError('Invalid DCX header')
    size, packed = struct.unpack_from('>II', plain, 28)
    if not 0 < size <= 128 * 1024**2 or not 0 < packed <= len(plain) - 76:
        raise ValueError('Invalid regulation size')
    payload = plain[76:76 + packed]
    if plain[40:44] == b'ZSTD':
        body = subprocess.run(['zstd', '-qdc', '--'], input=payload,
                              capture_output=True, check=True, timeout=30).stdout
    elif plain[40:44] == b'DFLT':
        body = zlib.decompress(payload)
    else:
        raise ValueError('Unsupported regulation compression')
    if len(body) != size or body[:4] != b'BND4':
        raise ValueError('Invalid binder contents')
    return body


def inventory(body):
    count, header, stride = struct.unpack_from('<iQ8xQ', body, 12)
    if (header, stride) != (64, 36) or not 0 < count <= 4096:
        raise ValueError('Unsupported binder index')
    tables = {}
    for index in range(count):
        packed, size, offset, _, name_offset = struct.unpack_from('<qqIII', body, header + stride * index + 8)
        if not 0 <= name_offset < len(body) or not 0 < packed == size <= len(body) - offset:
            raise ValueError('Invalid binder entry bounds')
        end = next((pos for pos in range(name_offset, min(len(body) - 1, name_offset + 2048), 2)
                    if body[pos:pos + 2] == b'\0\0'), None)
        if end is None:
            raise ValueError('Missing binder member name')
        name = body[name_offset:end].decode('utf-16-le').rsplit('\\', 1)[-1]
        if not re.fullmatch(r'\w+\.param', name) or name in tables:
            raise ValueError(f'Unexpected member {name}')
        table = body[offset:offset + size]
        if len(table) < 64 or table[44:48] != b'\0\x85\x07\0':
            raise ValueError(f'Unsupported parameter layout for {name}')
        version, rows = struct.unpack_from('<HH', table, 8)
        start = struct.unpack_from('<Q', table, 48)[0]
        if not 64 + 24 * rows <= start <= len(table):
            raise ValueError(f'Invalid parameter index for {name}')
        ids = Counter()
        for position in range(64, 64 + 24 * rows, 24):
            identifier, reserved, data, label = struct.unpack_from('<iIQQ', table, position)
            if reserved or not start <= data < len(table) or label > len(table):
                raise ValueError(f'Invalid parameter row for {name}')
            ids[identifier] += 1
        tables[name] = {'rows': rows, 'duplicate_ids': sum(n > 1 for n in ids.values()),
                        'data_version': version, 'sha256': sha(table)}
    return tables


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('regulation', type=Path)
    parser.add_argument('format_reference', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    raw = args.regulation.read_bytes()
    reference = args.format_reference.read_bytes()
    container = read_container(raw, reference.decode())
    tables = inventory(container)
    result = {'schema_version': 1, 'game': 'elden_ring_convergence', 'mod_version': None,
              'regulation_sha256': sha(raw), 'format_revision': FORMAT_REVISION,
              'format_sha256': sha(reference), 'binder_version': container[24:32].decode('ascii'),
              'tables': tables}
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + '\n')
    print(len(tables), 'tables,', sum(t['rows'] for t in tables.values()), 'parameter rows')


if __name__ == '__main__':
    main()
