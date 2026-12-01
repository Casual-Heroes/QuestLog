#!/usr/bin/env python3
"""Project bounded, typed records from the Convergence regulation."""
import argparse
import gzip
import json
import math
from pathlib import Path

from build_convergence_inventory import inventory, read_container, sha
from soulstruct.base.params.param import Param, TypedParam
from soulstruct.eldenring.params import paramdef

FIELDS = {
    'EquipParamWeapon': ('attackBasePhysics', 'attackBaseMagic', 'attackBaseFire',
                         'attackBaseThunder', 'attackBaseDark', 'weight',
                         'properStrength', 'properAgility', 'properMagic', 'properFaith', 'properLuck'),
    'EquipParamProtector': ('weight', 'neutralDamageCutRate', 'magicDamageCutRate',
                            'fireDamageCutRate', 'thunderDamageCutRate', 'darkDamageCutRate',
                            'toughnessCorrectRate'),
    'Magic': ('mp', 'stamina', 'slotLength', 'requirementIntellect', 'requirementFaith', 'requirementLuck'),
    'EquipParamAccessory': ('weight', 'refId'),
    'ShopLineupParam': ('equipId', 'equipType', 'value', 'eventFlag_forRelease'),
}


def project(body, verified):
    import struct
    count = struct.unpack_from('<i', body, 12)[0]
    for index in range(count):
        size, _, offset, _, name_at = struct.unpack_from('<qqIII', body, 64 + 36 * index + 8)
        end = next(i for i in range(name_at, name_at + 2048, 2) if body[i:i + 2] == bytes(2))
        filename = body[name_at:end].decode('utf-16-le').rsplit('\\', 1)[-1]
        table = filename.removesuffix('.param')
        if table not in FIELDS:
            continue
        definition = FIELDS[table]
        raw = body[offset:offset + size]
        source = verified[filename]
        if sha(raw) != source['sha256'] or source['duplicate_ids']:
            raise ValueError(f'Unverified table or ambiguous row identities for {table}')
        rows = TypedParam(getattr(paramdef, Param.detect_param_type(raw))).from_bytes(raw)
        if len(rows) != source['rows']:
            raise ValueError(f'Unexpected row count for {table}')
        records = []
        for ident, row in rows.items():
            native = row.to_dict(ignore_pads=True, ignore_defaults=False, use_internal_names=True)
            values = [native[key] for key in definition]
            if any(type(value) not in (int, float) or not math.isfinite(value) for value in values):
                raise ValueError(f'Invalid numeric source field in {table}/{ident}')
            records.append([ident, *[round(value, 6) if type(value) is float else value for value in values]])
        yield table, {'columns': definition, 'rows': records}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('regulation', 'format_reference', 'output'):
        p.add_argument(name, type=Path)
    args = p.parse_args()
    raw = args.regulation.read_bytes()
    body = read_container(raw, args.format_reference.read_text())
    records = dict(project(body, inventory(body)))
    output = {'game': 'elden_ring_convergence', 'regulation_sha256': sha(raw),
              'schema_version': 1, 'tables': records}
    args.output.write_bytes(gzip.compress(json.dumps(output, separators=(',', ':'), allow_nan=False).encode(), mtime=0))
    print({table: len(record['rows']) for table, record in records.items()})


if __name__ == '__main__':
    main()
