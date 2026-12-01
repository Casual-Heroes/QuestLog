"""Checksum-pinned Reforged 2.3.9.1 map and media supplement."""
from copy import deepcopy
from functools import lru_cache
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / 'runtime_data/err_map_site/releases/err-2.3.9.1-map-media-v1'
MANIFEST_SHA256 = 'c1df4152637042d959ca0c164cfb9314e818545d8544a501641db76bcc92c903'


@lru_cache(maxsize=1)
def manifest():
    raw = (ROOT / 'manifest.json').read_bytes()
    if hashlib.sha256(raw).hexdigest() != MANIFEST_SHA256:
        raise RuntimeError('Reforged map and media receipt mismatch')
    return json.loads(raw)


def icon_key(category, normalized_name):
    return manifest()['icon_names'].get(category, {}).get(normalized_name)


def icon_asset(key):
    receipt = manifest()['icons'].get(key)
    if receipt is None:
        return None
    path = ROOT / receipt['path']
    raw = path.read_bytes()
    if len(raw) != receipt['bytes'] or hashlib.sha256(raw).hexdigest() != receipt['sha256']:
        return None
    return path, receipt


def add_atlas_content(payload):
    source = manifest()
    payload['markers'].extend(deepcopy(source['markers']))
    payload['kinds'].append({'id': 'summoning_pool', 'label': 'Summoning Pools',
                             'color': '#d9b96e'})
    payload['map_marker_release'] = source['version']
