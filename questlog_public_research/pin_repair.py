"""Narrow operator-only repair of the two reviewed Tracker-only pin changes.

Never rebuilds a blanket inventory, drops a dependency, changes a release
version, data digest, grant or research registration. No service reload.
"""
from copy import deepcopy
import hashlib
import json
import os
import re
from pathlib import Path
import tempfile

from sqlalchemy import select,update
from app.alfador_ai import research_pins as pins,research_sessions_schema as s,research_adapters as adapters

REVIEWED={
    'app/alfador_tracker/enrollment.py':'c4fc0465b9fa9b27be5c0e0c2959c1937bc697f940215822854856483a75bd33',
    'app/alfador_tracker/gameplay_stream.py':'3e0f7348d571b1e2b1a864f66210180201a1e2c09ee0cf8d61da3994026701ff',
}


def require(value,code):
    if not value:raise RuntimeError(code)


def rebuild(document):
    result=deepcopy(document);changed=[]
    for entry in result['files']:
        actual=pins.entry(document['game'],entry['path'])
        if actual!=entry:
            require(entry['path'] in REVIEWED and actual['sha256']==REVIEWED[entry['path']],
                'unreviewed_native_dependency_changed')
            changed.append(entry['path']);entry.update(actual)
    require(set(REVIEWED)<=set(e['path'] for e in result['files']),'reviewed_dependency_missing')
    for relative,expected in REVIEWED.items():require(pins.entry(document['game'],relative)['sha256']==expected,'reviewed_source_changed')
    pins.verify(result)
    return result,changed


def candidates(db):
    rows=db.execute(select(s.releases).where(s.releases.c.game.in_(('elden_ring','err'))).order_by(s.releases.c.game)).mappings().all()
    require({r['game'] for r in rows}=={'elden_ring','err'},'expected_releases_missing')
    result=[]
    for row in rows:
        pin=json.loads(row['document_json'])
        require(len(pin['files'])==1,'unexpected_release_pin_layout')
        artifact=pin['files'][0]
        require(re.fullmatch(r'app/runtime_data/ai_research_pins/research-native-dependencies-[a-f0-9]{64}\.json',artifact['path']),
            'unexpected_dependency_manifest_path')
        path=pins.ROOT/artifact['path']
        require(path.is_file() and not any(p.is_symlink() for p in (path,*path.parents)) and path.stat().st_size<4*1024*1024,
            'dependency_manifest_path_unsafe')
        raw=path.read_bytes();require(hashlib.sha256(raw).hexdigest()==artifact['sha256'],'dependency_manifest_changed')
        document=json.loads(raw)
        require(document['game']==row['game'] and document['version']==pin['version'],'dependency_version_mismatch')
        updated,changes=rebuild(document)
        data=[e for e in updated['files'] if not e['path'].endswith('.py')]
        require(hashlib.sha256(pins.canonical(data)).hexdigest()==pin['data_digest'],'native_data_digest_changed')
        new_raw=pins.canonical(updated);digest=hashlib.sha256(new_raw).hexdigest()
        relative='app/runtime_data/ai_research_pins/research-native-dependencies-'+digest+'.json'
        new_pin={**pin,'calculator_digest':hashlib.sha256(pins.canonical([e for e in updated['files'] if e['path'].endswith('.py')])).hexdigest(),
            'files':[{'path':relative,'sha256':digest}]}
        result.append({'game':row['game'],'before':row['document_json'],'new_pin':new_pin,
            'document':updated,'raw':new_raw,'changed_paths':changes})
    return result


def apply(db,prepared,backup):
    """Caller owns one explicit transaction. Immutable files may remain on rollback."""
    for item in prepared:
        current=db.execute(select(s.releases.c.document_json).where(s.releases.c.game==item['game']).with_for_update()).scalar_one()
        require(current==item['before'],'concurrent_release_registry_change')
    for item in prepared:
        pins.verify(item['document'])
        name='before-'+item['game']+'.json';target=backup/name
        fd=os.open(target,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,'w') as stream:stream.write(item['before']);stream.flush();os.fsync(stream.fileno())
        path=pins.ROOT/item['new_pin']['files'][0]['path']
        require(not any(p.is_symlink() for p in (path,*path.parents)),'pin_path_symlink')
        if path.exists():require(path.read_bytes()==item['raw'],'immutable_pin_collision')
        else:
            fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o644)
            with os.fdopen(fd,'wb') as stream:stream.write(item['raw']);stream.flush();os.fsync(stream.fileno())
            os.chmod(path,0o644)
        db.execute(update(s.releases).where(s.releases.c.game==item['game']).values(document_json=json.dumps(item['new_pin'],sort_keys=True)))
        adapters.release(db,item['game'])
