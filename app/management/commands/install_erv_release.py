"""Validate the supplied Vins archive and install a separate reference product."""
import gzip
import hashlib
import json
import os
import re
import stat
import tempfile
from collections import defaultdict
from pathlib import Path,PurePosixPath
from zipfile import ZipFile

from django.core.management.base import BaseCommand,CommandError
from app.elden_ring_vins.release import ROOT


def encoded(value):return gzip.compress(json.dumps(value,separators=(',',':'),ensure_ascii=False).encode(),mtime=0)


class Command(BaseCommand):
    help='Verify every ERV manifest member and stage isolated public reference records; no database changes.'
    def add_arguments(self,parser):
        parser.add_argument('archive');parser.add_argument('--activate',action='store_true')
    def handle(self,*args,**options):
        archive=Path(options['archive'])
        digest=hashlib.sha256(archive.read_bytes()).hexdigest();key='erv-1.9.1-'+digest[:12]
        target=ROOT/'releases'/key
        if target.exists():raise CommandError('Release already exists; refusing to overwrite it.')
        ROOT.mkdir(parents=True,exist_ok=True);(ROOT/'releases').mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='erv-stage-',dir=ROOT) as temp:
            stage=Path(temp);(stage/'records').mkdir();(stage/'icons').mkdir()
            with ZipFile(archive) as z:
                infos=z.infolist();names=[i.filename for i in infos];base='erv_1_9_1_site_handoff/'
                if len(names)!=len(set(names)) or len(names)>15000 or sum(i.file_size for i in infos)>1024**3:raise CommandError('Unsafe archive size or duplicate members')
                for info in infos:
                    p=PurePosixPath(info.filename)
                    if p.is_absolute() or '..' in p.parts or '\\' in info.filename or not info.filename.startswith(base) or stat.S_ISLNK(info.external_attr>>16) or info.file_size>100*1024**2:raise CommandError('Unsafe archive member')
                manifest=json.loads(z.read(base+'manifest.json'));validation=json.loads(z.read(base+'validation.json'))
                if (manifest.get('schema')!='questlog.erv-release-manifest.v1' or manifest.get('game')!='erv' or manifest.get('version')!='1.9.1' or manifest.get('validation_status')!='PASS' or validation.get('game')!='erv' or validation.get('version')!='1.9.1' or validation.get('status')!='PASS' or validation.get('failed_checks')):raise CommandError('Invalid Vins validation/identity')
                entries=manifest['files']
                if len(entries)!=manifest['file_count'] or len(entries)!=len(infos)-1:raise CommandError('Incomplete manifest')
                verified=set()
                for entry in entries:
                    rel=entry['path'];p=PurePosixPath(rel)
                    if p.is_absolute() or '..' in p.parts or '\\' in rel or rel in verified:raise CommandError('Unsafe manifest path')
                    verified.add(rel);raw=z.read(base+rel)
                    if len(raw)!=entry['bytes'] or hashlib.sha256(raw).hexdigest()!=entry['sha256']:raise CommandError('Vins manifest checksum mismatch')
                if {n[len(base):] for n in names}!=(verified|{'manifest.json'}):raise CommandError('Unmanifested member')
                data=lambda name:json.loads(z.read(base+'data/'+name+'.json'))
                items=data('items_catalog');bosses=data('bosses');talk=data('quests_and_npcs');locations=data('item_locations')
                for payload in (items,bosses,talk,locations):
                    if payload.get('game')!='erv' or payload.get('version')!='1.9.1':raise CommandError('Cross-game data rejected')
                by_location={r['location_id']:r for r in locations['locations']};by_item=defaultdict(list)
                for edge in locations['edges']:
                    if edge['location_id'] not in by_location:raise CommandError('Dangling location edge')
                    by_item[edge['item_id']].append({**by_location[edge['location_id']],'evidence':edge})
                icon_ids=set()
                for name in verified:
                    if re.fullmatch(r'icons/item_\d+\.webp',name):
                        raw=z.read(base+name)
                        if not(raw[:4]==b'RIFF' and raw[8:12]==b'WEBP'):raise CommandError('Invalid raster icon')
                        (stage/'icons'/Path(name).name).write_bytes(raw);icon_ids.add(int(Path(name).stem.split('_')[-1]))
                index=[]
                def save(row,category,key,title,description,placement):
                    if not key.startswith('erv:'):raise CommandError('Cross-game record')
                    row={**row,'game':'erv','version':'1.9.1','location_records':placement}
                    raw=encoded(row);(stage/'records'/(hashlib.sha256(key.encode()).hexdigest()+'.json.gz')).write_bytes(raw)
                    icon=row.get('icon_id');icon_url=f'/api/soulslike/vins/icons/{icon}/' if type(icon) is int and icon in icon_ids else None
                    index.append({'stable_id':key,'name':title,'description':description or '', 'type':category,'catalog_entity_type':category,
                        'game':'erv','version':'1.9.1','weight':row.get('weight'),'requirements':row.get('requirements') or {},
                        'icon_url':icon_url,'location_count':len(placement),'record_sha256':hashlib.sha256(raw).hexdigest(),
                        'detail_url':'/soulslike/database/elden-ring-vins/'+category+'/'+hashlib.sha256(key.encode()).hexdigest()[:24]+'/',
                        'route_id':hashlib.sha256(key.encode()).hexdigest()[:24]})
                types={'weapon':'weapons','armor':'armor','talisman':'talismans','goods':'goods','gem':'ashes'}
                for row in items['records']:
                    item_key=row['stable_id'];save(row,types[row.get('category') or row.get('item_type')],item_key,row['name'],row.get('effect_description') or row.get('description') or row.get('lore_description') or row.get('caption'),by_item.get(item_key,[]))
                for row in bosses['records']:
                    if row.get('publish_record') is True:save(row,'bosses',row['stable_id'],row['name'],'Boss encounter',row.get('exact_placements') or [])
                for row in talk['records']:
                    save(row,'npcs',row['stable_id'],' / '.join(row.get('npc_names') or []) or 'Dialogue '+str(row['talk_id']), 'NPC dialogue and quest references',row.get('placements') or [])
                if len({r['stable_id'] for r in index})!=len(index):raise CommandError('Duplicate record identity')
                raw=encoded({'game':'erv','version':'1.9.1','archive_sha256':digest,'release_id':key,'records':index,'capabilities':{'reference':True,'calculations':False,'builds':False,'journeys':False}})
                (stage/'index.json.gz').write_bytes(raw)
                (stage/'manifest.json').write_bytes(z.read(base+'manifest.json'));(stage/'validation.json').write_bytes(z.read(base+'validation.json'))
            # This product contains public reference data only. TemporaryDirectory
            # defaults to 0700, which would hide the release from www-data.
            stage.chmod(0o755)
            os.replace(stage,target)
            pointer={'release_id':key,'archive_sha256':digest,'index_sha256':hashlib.sha256(raw).hexdigest()}
            if options['activate']:
                with tempfile.NamedTemporaryFile(mode='w',dir=ROOT,delete=False) as stream:
                    json.dump(pointer,stream);os.fchmod(stream.fileno(),0o644);temporary=stream.name
                os.replace(temporary,ROOT/'active.json')
            self.stdout.write(json.dumps({**pointer,'records':len(index),'manifest_members_verified':len(verified),'activated':options['activate'],'database_changed':False,'services_restarted':False}))
