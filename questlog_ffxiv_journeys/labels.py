"""Pinned public name projection, never an identity or live-progress authority."""
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
from sqlite3 import Error as SQLiteError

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


@lru_cache(maxsize=1)
def quest_reference():
    from django.conf import settings
    from questlog_ffxiv_world.index import Catalog
    from questlog_ffxiv_world.mappings import MappedCatalog

    root = Path(settings.BASE_DIR) / 'app/runtime_data/ffxiv_world/ffxiv-world-20261114-reference01'
    catalog = Catalog(root / 'catalog.sqlite',
                      'ce5d90565c18c404c1009458f08f1f8e4b66b9ccb2b350e0810cad2f872ee91d',
                      game_version='2026.11.03.0000.0000', language='English')
    return MappedCatalog(catalog, root / 'mappings.sqlite',
                         'c6a4ec5419831868cf51be88c8c7fcebe91453a06f5c74b8f910f3b2ec666714')


def quest_reference_row(work_id):
    from questlog_ffxiv_world.index import WorldError

    try:
        result = quest_reference().resolve_quest_work(work_id)
    except (OSError, SQLiteError, WorldError):
        return None, None
    if result['status'] == 'static_candidate' and result['candidate_count'] == 1:
        record = result['candidates'][0]['record']
        title = record.get('title') if isinstance(record, dict) else None
        if isinstance(title, str) and 0 < len(title) <= 512:
            title = re.sub(r'^[\s\ue000-\uf8ff]+', '', title)
            if title:
                return title, record.get('row_id')
    return None, None
