"""Pinned public name projection, never an identity or live-progress authority."""
from functools import lru_cache
import hashlib
import json
from pathlib import Path

SHA256 = 'a3e1b366f6af40472973c60eae13d1bdaae148abde3515d2560c959408ba8cd8'


@lru_cache(maxsize=1)
def tables():
    try:
        raw = (Path(__file__).parent/'data/en-v1.json').read_bytes()
    except OSError:
        return {}
    if hashlib.sha256(raw).hexdigest() != SHA256:
        return {}
    value = json.loads(raw)
    if value.get('schema') != 'alfador.ffxiv.names.v1':
        return {}
    return value['tables']


def label(table, identity):
    if type(identity) is not int:
        return None
    value = tables().get(table,{}).get(str(identity))
    return value if isinstance(value,str) and 0 < len(value) <= 512 else None
