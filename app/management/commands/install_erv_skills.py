"""Decode actual Vins skill costs with a pinned layout; never borrow ER/ERR rows."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
from zipfile import ZipFile
from django.core.management.base import BaseCommand,CommandError
from app.elden_ring_vins.param_decode import SOURCE_ARCHIVE_SHA256,EXTRA_SCHEMAS,decode_param,encoded
from app.elden_ring_vins.release import ROOT,stored_records,stored_record


def install(archive,schema,*,root=ROOT,activate=False):
    with Path(archive).open('rb') as stream:
        if hashlib.file_digest(stream,'sha256').hexdigest()!=SOURCE_ARCHIVE_SHA256:
            raise ValueError('Source archive checksum mismatch')
        stream.seek(0)
        with ZipFile(stream) as z:
            prefix='erv_1_9_1_site_handoff/'
            manifest=json.loads(z.read(prefix+'manifest.json'))
            member='source/regulation-bin-v.1.9.1/SwordArtsParam.param'
            entry=next(r for r in manifest['files'] if r['path']==member)
            raw=z.read(prefix+member)
            if len(raw)!=entry['bytes'] or hashlib.sha256(raw).hexdigest()!=entry['sha256']:
                raise ValueError('Skill source manifest mismatch')
    layout=Path(schema)
    if layout.stat().st_size>1024**2:raise ValueError('Oversized skill schema')
    rows,_=decode_param('SwordArtsParam',raw,layout.read_bytes());by_id={r['id']:r for r in rows};checks=0
    for item in stored_records('weapons'):
        skill=stored_record(item['stable_id']).get('skill') or {}
        if not skill.get('param'):continue
        decoded=by_id[skill['id']]['fields']
        for key,value in skill['param'].items():
            if type(value) in (int,float):
                if decoded.get(key)!=value:raise ValueError('Embedded skill evidence disagrees with decoded data')
                checks+=1
    data={'schema':'questlog.erv-skills.v1','game':'erv','version':'1.9.1',
        'archive_sha256':SOURCE_ARCHIVE_SHA256,'source_sha256':hashlib.sha256(raw).hexdigest(),
        'schema_sha256':EXTRA_SCHEMAS['SwordArtsParam'],'rows':rows}
    raw=encoded(data);digest=hashlib.sha256(raw).hexdigest();parent=Path(root)/'skills';parent.mkdir(parents=True,exist_ok=True)
    target=parent/(digest+'.json.gz')
    if target.exists():
        if target.read_bytes()!=raw:raise ValueError('Existing skill release differs')
    else:
        with target.open('xb') as stream:stream.write(raw)
    if activate:
        with tempfile.NamedTemporaryFile(mode='w',dir=root,delete=False) as stream:
            json.dump({'sha256':digest,'archive_sha256':SOURCE_ARCHIVE_SHA256},stream)
            os.fchmod(stream.fileno(),0o644);temporary=stream.name
        os.replace(temporary,Path(root)/'skills-active.json')
    return {'rows':len(rows),'matched_embedded_fields':checks,'sha256':digest,'activated':activate,'services_restarted':False}


class Command(BaseCommand):
    def add_arguments(self,parser):
        parser.add_argument('archive');parser.add_argument('--schema',required=True);parser.add_argument('--activate',action='store_true')
    def handle(self,*args,**options):
        try:result=install(options['archive'],options['schema'],activate=options['activate'])
        except (ValueError,OSError,KeyError) as exc:raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(result,sort_keys=True))
