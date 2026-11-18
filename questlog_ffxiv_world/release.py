"""Operator-pinned public artifacts, never model/caller-controlled filesystem paths."""
from functools import lru_cache
import hashlib
import json
from pathlib import Path
from app.alfador_ai.protocol import Denied
from .index import Catalog,digest,require
from .mappings import MappedCatalog

ROOT=Path('/srv/ch-webserver')
DATA_ROOT='app/runtime_data/ffxiv_world/'
CODE=tuple('questlog_ffxiv_world/'+name for name in (
    '__init__.py','index.py','contracts.py','schedule.py','service.py','mappings.py','release.py',
    'broker.py','broker_schema.py','broker_wire.py','broker_wsgi.py'))+(
    'app/alfador_ai/protocol.py','app/alfador_ai/service.py','app/alfador_ai/research_policy.py',
    'app/questlog_web/hub_access.py','app/questlog_web/models.py','app/alfador_ai/schema.py','app/alfador_ai/research_schema.py',
    'app/alfador_ai/introspection_wsgi.py','app/alfador_tracker/database.py','app/db.py')


def path(relative,data=False):
    require(isinstance(relative,str) and not Path(relative).is_absolute() and '..' not in Path(relative).parts
        and (relative.startswith(DATA_ROOT) and relative.endswith('.sqlite') if data else relative in CODE),'invalid_release_path')
    result=ROOT/relative
    require(result.is_file() and not any(v.is_symlink() for v in (result,*result.parents)),'release_file_unavailable')
    return result


def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False)


def fingerprint(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def check(document):
    require(isinstance(document,dict) and set(document)=={'schema','game_version','language','catalog','mappings','code'},'invalid_release_document')
    require(document['schema']=='questlog.ffxiv-world-broker-release.v1' and set(document['code'])==set(CODE),'invalid_release_document')
    for name,expected in document['code'].items():
        require(digest(path(name))==expected,'release_source_changed')
    for key in ('catalog','mappings'):
        entry=document[key]
        require(isinstance(entry,dict) and set(entry)=={'path','sha256'},'invalid_release_document')
        path(entry['path'],True)
    catalog=_load(canonical(document))
    catalog.check()
    require(catalog.catalog.metadata['game_version']==document['game_version']
        and catalog.catalog.metadata['language']==document['language'],'release_version_mismatch')
    return catalog


@lru_cache(maxsize=2)
def _load(encoded):
    value=json.loads(encoded)
    base=Catalog(path(value['catalog']['path'],True),value['catalog']['sha256'],
        game_version=value['game_version'],language=value['language'])
    return MappedCatalog(base,path(value['mappings']['path'],True),value['mappings']['sha256'])


def describe(document):
    catalog=check(document)
    return {'game':'ffxiv','game_version':document['game_version'],'language':document['language'],
        'release_digest':fingerprint(document),'catalog_sha256':document['catalog']['sha256'],
        'mappings_sha256':document['mappings']['sha256'],
        'source_export_sha256':catalog.catalog.metadata['source_sha256'],
        'mapping_evidence_level':catalog.metadata['evidence_level'],'native_live_mapping_verified':False}
