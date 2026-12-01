"""Project boss phase evidence from the already approved original Vins archive."""
import gzip
import hashlib
import json
from zipfile import ZipFile
from pathlib import Path
from django.core.management.base import BaseCommand,CommandError
from app.elden_ring_vins.release import ROOT,release


class Command(BaseCommand):
    def add_arguments(self,parser):parser.add_argument('archive')

    def handle(self,*args,**options):
        path,index=release();archive=Path(options['archive'])
        with archive.open('rb') as source:
            if hashlib.file_digest(source,'sha256').hexdigest()!=index['archive_sha256']:
                raise CommandError('Archive is not the installed Vins release')
        manifest=json.loads((path/'manifest.json').read_text())
        member='evidence/boss_phase_contracts.json'
        receipt=next(row for row in manifest['files'] if row['path']==member)
        with ZipFile(archive) as z:
            raw=z.read('erv_1_9_1_site_handoff/'+member)
        if len(raw)!=receipt['bytes'] or hashlib.sha256(raw).hexdigest()!=receipt['sha256']:
            raise CommandError('Boss evidence checksum mismatch')
        data=json.loads(raw)
        if data['schema']!='questlog.soulslike.boss_phase_contracts.v3' or data['game']!='elden_ring_vins' or data['game_version']!='1.9.1':raise CommandError('Wrong game evidence')
        target=ROOT/'boss-evidence'
        if target.exists():raise CommandError('Evidence exists; refusing overwrite')
        target.mkdir(mode=0o755);receipts={}
        for encounter in data['encounters']:
            identity=encounter['encounter_id']
            if identity in receipts:raise CommandError('Duplicate encounter')
            raw=gzip.compress(json.dumps(encounter,separators=(',',':'),allow_nan=False).encode(),mtime=0)
            (target/(hashlib.sha256(identity.encode()).hexdigest()+'.json.gz')).write_bytes(raw)
            receipts[identity]=hashlib.sha256(raw).hexdigest()
        raw=json.dumps(receipts,sort_keys=True).encode();(ROOT/'boss-evidence-index.json').write_bytes(raw)
        (ROOT/'boss-evidence-active.json').write_text(json.dumps({'base_archive_sha256':index['archive_sha256'],'index_sha256':hashlib.sha256(raw).hexdigest()}))
        self.stdout.write(json.dumps({'encounters':len(receipts),'source_sha256':receipt['sha256'],'services_restarted':False}))
