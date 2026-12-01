"""Pinned Vins supplements. Fixed banks only; no ER/ERR calculator fallback."""
import gzip
import hashlib
import json
import re
import sqlite3
from functools import lru_cache

from .release import ROOT, release

BANKS = frozenset({'EquipParamWeapon', 'ReinforceParamWeapon', 'CalcCorrectGraph',
                   'AttackElementCorrectParam', 'SpEffectParam', 'Magic',
                   'AtkParam_Pc', 'BehaviorParam_PC'})


@lru_cache(maxsize=2)
def supplement(kind):
    if kind not in {'calculator', 'asset_contract'}:
        raise ValueError('Unknown Vins supplement')
    pointer = json.loads((ROOT / (kind + '-active.json')).read_text())
    key = pointer['release_id']
    if not re.fullmatch(kind + r'-[a-f0-9]{12}', key):
        raise ValueError('Invalid supplement identity')
    path = ROOT / 'supplements' / key
    raw = (path / 'metadata.json').read_bytes()
    if hashlib.sha256(raw).hexdigest() != pointer['metadata_sha256']:
        raise ValueError('Supplement metadata checksum mismatch')
    metadata = json.loads(raw)
    if metadata['base_archive_sha256'] != release()[1]['archive_sha256']:
        raise ValueError('Supplement belongs to a different reference release')
    return path, metadata


def read_document(kind, name):
    path, metadata = supplement(kind)
    if name not in metadata['documents']:
        raise ValueError('Unknown supplement document')
    raw = (path / (name + '.json.gz')).read_bytes()
    if hashlib.sha256(raw).hexdigest() != metadata['documents'][name]:
        raise ValueError('Supplement document checksum mismatch')
    return json.loads(gzip.decompress(raw))


def bank_row(bank, row_id):
    if bank not in BANKS or type(row_id) is not int:
        raise ValueError('Unknown bank or invalid row identity')
    path, _ = supplement('calculator')
    with sqlite3.connect((path / 'banks.sqlite3').as_uri() + '?mode=ro&immutable=1', uri=True) as db:
        result = db.execute('SELECT payload, sha256 FROM rows WHERE bank=? AND id=?', (bank, row_id)).fetchone()
    if result is None:
        raise ValueError('Required Vins regulation row is missing')
    raw, digest = result
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError('Vins regulation row checksum mismatch')
    return json.loads(gzip.decompress(raw))


def bank_rows(bank):
    """Iterate a fixed, pinned bank; never accept table names or SQL from HTTP."""
    if bank not in BANKS:
        raise ValueError('Unknown Vins bank')
    path, _ = supplement('calculator')
    with sqlite3.connect((path / 'banks.sqlite3').as_uri() + '?mode=ro&immutable=1', uri=True) as db:
        for raw, digest in db.execute('SELECT payload, sha256 FROM rows WHERE bank=? ORDER BY id', (bank,)):
            if hashlib.sha256(raw).hexdigest() != digest:
                raise ValueError('Vins regulation row checksum mismatch')
            yield json.loads(gzip.decompress(raw))
