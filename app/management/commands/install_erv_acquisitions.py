"""Derive pinned public acquisition joins; no guessed map/actor names."""
import gzip
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
from zipfile import ZipFile
from django.core.management.base import BaseCommand,CommandError
from app.elden_ring_vins.param_decode import SOURCE_ARCHIVE_SHA256,decoded_row
from app.elden_ring_vins.release import ROOT

PREFIX='erv_1_9_1_site_handoff/'


def install(archive,*,root=ROOT,activate=False):
    npc_cache={};result={};shops={};enemy_lots={}
    def npc_info(identity):
        if identity not in npc_cache:
            row=decoded_row('NpcParam',identity) if type(identity) is int and identity>=0 else None
            npc_cache[identity]=({'name':row['raw_name'],'lot_id':row['fields'].get('itemLotId_enemy')}
                                 if row else None)
        return npc_cache[identity]
    from app.elden_ring_vins.release import stored_records,stored_record
    wanted_lots=set();shop_ids=set()
    for row in stored_records():
        if row['type'] not in ('weapons','armor','talismans','goods','ashes'):continue
        for acquisition in stored_record(row['stable_id']).get('acquisitions') or []:
            if acquisition.get('source_type')=='enemy_lot':wanted_lots.add(acquisition.get('lot_id'))
            if acquisition.get('source_type')=='shop':shop_ids.add(acquisition.get('shop_row_id',acquisition.get('row_id')))
    shop_ids={identity for identity in shop_ids if type(identity) is int}
    with Path(archive).open('rb') as stream:
        if hashlib.file_digest(stream,'sha256').hexdigest()!=SOURCE_ARCHIVE_SHA256:
            raise ValueError('Source archive checksum mismatch')
        stream.seek(0)
        with ZipFile(stream) as z:
            manifest=json.loads(z.read(PREFIX+'manifest.json'))
            files={e['path']:e for e in manifest['files']}
            def read(name):
                entry=files[name]
                if entry['bytes']>32*1024**2:raise ValueError('Oversized evidence member')
                raw=z.read(PREFIX+name)
                if len(raw)!=entry['bytes'] or hashlib.sha256(raw).hexdigest()!=entry['sha256']:
                    raise ValueError('Source evidence checksum mismatch')
                return json.loads(raw)
            locations=read('data/item_locations.json')['locations']
            talks=read('data/quests_and_npcs.json')['records']
            maps={}
            for location in locations:maps.setdefault(location['map_id'],[]).append(location)
            map_index=read('evidence/effective_maps_index.json')
            if map_index.get('game')!='erv' or map_index.get('version')!='1.9.1':
                raise ValueError('Effective-map identity mismatch')
            for entry in map_index['maps']:maps.setdefault(entry['map'],[])
            for map_id,rows in sorted(maps.items()):
                document=read('evidence/maps_effective/'+map_id+'.json')
                entries=document['entries'];actors={}
                for actor in entries.get('characters',[]):actors.setdefault(actor['name'],[]).append(actor)
                # Recover omitted item-location edges only when the actual
                # placed actor points directly at the item's exact enemy lot.
                for name,candidates in actors.items():
                    if len(candidates)!=1 or candidates[0].get('type')!='MSBCharacter':continue
                    actor=candidates[0];npc=npc_info(actor.get('character_id'))
                    position=actor.get('translate') or []
                    if (not npc or not npc['name'] or npc['lot_id'] not in wanted_lots
                            or len(position)!=3 or not all(type(v) in (int,float) and math.isfinite(v) for v in position)):
                        continue
                    enemy_lots.setdefault(str(npc['lot_id']),[]).append({
                        'status':'verified','source_type':'enemy_lot','name':npc['name'],
                        'map_id':map_id,'part_name':name,'npc_param_id':actor['character_id'],
                        'lot_ids':[npc['lot_id']],'local_xyz':position,'site_coordinate':None,'area_name':None,
                        'source_member':'evidence/maps_effective/'+map_id+'.json'})
                treasures={}
                for treasure in entries.get('treasures',[]):
                    treasures.setdefault(treasure.get('treasure_part'),[]).append(treasure)
                for location in rows:
                    identity=location['location_id'];kind=location['location_type'];part=location.get('part_name')
                    value={'source_type':kind,'map_id':map_id,'part_name':part,'status':'unresolved',
                           'local_xyz':location.get('local_xyz'),'site_coordinate':location.get('site_coordinate'),
                           'area_name':None,'source_member':'evidence/maps_effective/'+map_id+'.json'}
                    if kind=='map_lot':
                        actual=treasures.get(part,[])
                        if actual:
                            value.update(status='verified',name='Treasure pickup',lot_ids=sorted({r['item_lot'] for r in actual if r.get('item_lot',-1)>=0}))
                    else:
                        matches=actors.get(part,[])
                        if len(matches)==1 and matches[0].get('type')=='MSBCharacter':
                            actor=matches[0];npc_id=actor.get('character_id')
                            position=location.get('local_xyz') or [];actual=actor.get('translate') or []
                            # Merchant exports round coordinates to two decimals.
                            if (len(position)!=3 or len(actual)!=3 or not all(
                                    type(a) in (int,float) and type(b) in (int,float)
                                    and math.isfinite(a) and math.isfinite(b) and abs(a-b)<=0.006
                                    for a,b in zip(position,actual))):
                                result[identity]=value;continue
                            npc=npc_info(npc_id)
                            if npc:
                                value.update(status='verified',name=npc['name'] or None,
                                    npc_param_id=npc_id,talk_id=actor.get('talk_id'),lot_ids=[npc['lot_id']])
                    result[identity]=value
            # A speaker's explicit shop ranges, not the exporter-wide merchant
            # location fan-out, establish who actually offers a shop row.
            valid_actors={(r['map_id'],r['part_name']):r for r in result.values() if r['status']=='verified' and r['source_type']=='merchant'}
            talk_urls={r['stable_id']:r['detail_url'] for r in stored_records('npcs')}
            for talk in talks:
                names=sorted(set(n for n in talk.get('npc_names',[]) if n and 'dummy' not in n.casefold()))
                if not names:continue
                placements=[]
                for place in talk.get('placements',[]):
                    actor=valid_actors.get((place['map_id'],place.get('part_name')))
                    if actor and actor.get('talk_id')==talk['talk_id']:placements.append(actor)
                if not placements:continue
                for low,high in talk.get('shop_ranges') or []:
                    for shop_id in shop_ids:
                        if low<=shop_id<=high:
                            shops.setdefault(str(shop_id),[]).append({'name':' / '.join(names),'placements':placements,
                                'url':talk_urls.get(talk['stable_id']),'talk_id':talk['talk_id']})
    from app.elden_ring_vins.knowledge import class_rows
    classes={};starting_items={}
    for selected in class_rows():
        entry={'name':selected['name'],'url':selected['detail_url'],'class_id':selected['stable_id']}
        classes.setdefault(str(selected['source_rows']['CharaInitParam']),[]).append(entry)
        for equipment in selected['starting_equipment']:
            if equipment.get('status')=='resolved' and equipment.get('stable_id'):
                group=starting_items.setdefault(equipment['stable_id'],[])
                if entry not in group:group.append(entry)
    data={'schema':'questlog.erv-acquisition-sources.v1','game':'erv','version':'1.9.1',
          'archive_sha256':SOURCE_ARCHIVE_SHA256,'locations':result,'shops':shops,'classes':classes,
          'starting_items':starting_items,'enemy_lots':enemy_lots}
    decoded=json.dumps(data,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()
    if len(decoded)>32*1024**2:raise ValueError('Oversized acquisition document')
    raw=gzip.compress(decoded,mtime=0)
    if len(raw)>8*1024**2:raise ValueError('Oversized acquisition index')
    digest=hashlib.sha256(raw).hexdigest();parent=Path(root)/'acquisitions';parent.mkdir(parents=True,exist_ok=True)
    target=parent/(digest+'.json.gz')
    if not target.exists():
        with target.open('xb') as out:out.write(raw)
    elif target.read_bytes()!=raw:raise ValueError('Existing index differs')
    if activate:
        with tempfile.NamedTemporaryFile(mode='w',dir=root,delete=False) as out:
            json.dump({'sha256':digest,'archive_sha256':SOURCE_ARCHIVE_SHA256},out)
            os.fchmod(out.fileno(),0o644);temporary=out.name
        os.replace(temporary,Path(root)/'acquisition-active.json')
    return {'activated':activate,'locations':len(result),'verified_actor_or_pickup_locations':sum(r['status']=='verified' for r in result.values()),
            'verified_shop_rows':len(shops),'placed_enemy_lots':len(enemy_lots),'sha256':digest,'services_restarted':False}


class Command(BaseCommand):
    def add_arguments(self,parser):
        parser.add_argument('archive');parser.add_argument('--activate',action='store_true')
    def handle(self,*args,**options):
        try:result=install(options['archive'],activate=options['activate'])
        except (ValueError,OSError,KeyError) as exc:raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(result,sort_keys=True))
