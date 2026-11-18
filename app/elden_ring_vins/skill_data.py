"""Verified Vins SwordArts rows, separate from the original derived PARAM release."""
from functools import lru_cache
import gzip
import hashlib
import io
import json
import re
from .release import ROOT, release
from .param_decode import EXTRA_SCHEMAS, SOURCE_ARCHIVE_SHA256


@lru_cache(maxsize=1)
def skills():
    pointer=ROOT/'skills-active.json'
    if not pointer.exists():return {}
    if pointer.stat().st_size>4096:raise ValueError('Oversized skill pointer')
    receipt=json.loads(pointer.read_bytes());digest=receipt['sha256']
    if not re.fullmatch('[0-9a-f]{64}',digest):raise ValueError('Invalid skill digest')
    if receipt['archive_sha256']!=release()[1]['archive_sha256']:raise ValueError('Skill release mismatch')
    path=ROOT/'skills'/(digest+'.json.gz')
    if path.stat().st_size>1024**2:raise ValueError('Oversized skill index')
    raw=path.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=digest:raise ValueError('Skill checksum mismatch')
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:decoded=stream.read(4*1024**2+1)
    if len(decoded)>4*1024**2:raise ValueError('Oversized skill payload')
    data=json.loads(decoded)
    if (data['schema']!='questlog.erv-skills.v1' or data['game']!='erv' or data['version']!='1.9.1'
            or data['archive_sha256']!=SOURCE_ARCHIVE_SHA256
            or data['schema_sha256']!=EXTRA_SCHEMAS['SwordArtsParam']):
        raise ValueError('Skill data identity mismatch')
    return {row['id']:row for row in data['rows']}
