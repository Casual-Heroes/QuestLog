"""Vins acquisition presentation from exact lot, actor and dialogue joins."""
from functools import lru_cache
import gzip
import hashlib
import json
import io
import re
from .release import ROOT, release


@lru_cache(maxsize=1)
def source_index():
    pointer=ROOT/'acquisition-active.json'
    if not pointer.exists():return {'locations':{},'shops':{}}
    if pointer.stat().st_size>4096:raise ValueError('Oversized acquisition pointer')
    receipt=json.loads(pointer.read_bytes());digest=receipt['sha256']
    if not re.fullmatch('[0-9a-f]{64}',digest):raise ValueError('Invalid acquisition identity')
    if receipt['archive_sha256']!=release()[1]['archive_sha256']:raise ValueError('Acquisition release mismatch')
    path=ROOT/'acquisitions'/(digest+'.json.gz')
    if path.stat().st_size>8*1024**2:raise ValueError('Oversized acquisition index')
    raw=path.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=digest:raise ValueError('Acquisition checksum mismatch')
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
        decoded=stream.read(32*1024**2+1)
    if len(decoded)>32*1024**2:raise ValueError('Oversized acquisition document')
    data=json.loads(decoded)
    if (data.get('schema')!='questlog.erv-acquisition-sources.v1' or data.get('game')!='erv'
            or data.get('version')!='1.9.1' or data.get('archive_sha256')!=receipt['archive_sha256']):
        raise ValueError('Acquisition identity mismatch')
    return data


def acquisition_details(source, index=None):
    """Group duplicate presentation, retaining every original reference in evidence.

    Names and area labels must come from verified joins, never model prefixes,
    rounded IDs, or another game's catalog. Character loadouts are not drops.
    """
    index=source_index() if index is None else index
    locations=source.get('location_records') or []
    groups={};unresolved={};loadouts=0;seen_places={}
    def add(kind,label,acquisition,places=(),url=None):
        quantity=acquisition.get('quantity')
        price=acquisition.get('price')
        key=(kind,label,quantity,price,url)
        group=groups.setdefault(key,{'source_label':kind,'label':label,'quantity':quantity,
            'price':price,'description':' · '.join(([f'Quantity {quantity}'] if quantity is not None else [])+
                ([f'Price {price}'] if price is not None else [])),
            'url':url,'placements':[],'source_references':[]})
        if acquisition not in group['source_references']:group['source_references'].append(acquisition)
        seen=seen_places.setdefault(key,set())
        for place in places:
            place_key=(place.get('map_id'),place.get('part_name'),place.get('event_id'),place.get('npc_param_id'))
            if place_key not in seen:
                group['placements'].append(place);seen.add(place_key)
    for selected in index.get('starting_items',{}).get(source.get('stable_id'),[]):
        add('Starting class',selected['name'],{'source_type':'starting_class',
            'class_id':selected['class_id']},url=selected['url'])
    for acquisition in source.get('acquisitions') or []:
        kind=acquisition.get('source_type')
        if kind=='character_loadout':
            classes=index.get('classes',{}).get(str(acquisition.get('chara_init_id')),[])
            if classes:
                for selected in classes:add('Starting class',selected['name'],acquisition,url=selected['url'])
            else:loadouts+=1
            continue
        if kind=='shop':
            shops=index.get('shops',{}).get(str(acquisition.get('shop_row_id',acquisition.get('row_id'))),[])
            if shops:
                for shop in shops:add('Shop',shop['name'],acquisition,shop.get('placements',[]),shop.get('url'))
            else:unresolved[kind]=unresolved.get(kind,0)+1
            continue
        if kind not in ('enemy_lot','map_lot'):
            unresolved[kind or 'other']=unresolved.get(kind or 'other',0)+1;continue
        matches=[]
        for location in locations:
            if acquisition.get('lot_id') not in (location.get('evidence') or {}).get('lot_ids',[]):continue
            proven=index.get('locations',{}).get(location.get('location_id'))
            if (proven and proven.get('status')=='verified' and proven.get('source_type')==kind
                    and acquisition.get('lot_id') in proven.get('lot_ids',[])):
                matches.append(proven)
        if not matches and kind=='enemy_lot':
            matches=[place for place in index.get('enemy_lots',{}).get(str(acquisition.get('lot_id')),[])
                     if place.get('status')=='verified' and place.get('source_type')=='enemy_lot'
                     and acquisition.get('lot_id') in place.get('lot_ids',[])]
        if not matches and kind=='map_lot':
            for area in source.get('map_area_locations') or []:
                if (area.get('lot_id')==acquisition.get('lot_id')
                        and area.get('classification')=='exact_event_map_dynamic_reward'):
                    matches.append({'map_id':area['map_id'],'area_name':None,'local_xyz':None,
                        'name':'Event-based reward','status':'verified_event_area',
                        'event_id':area.get('event_id'),'source_type':'event_reward'})
        if not matches:
            unresolved[kind]=unresolved.get(kind,0)+1;continue
        for place in matches:
            label=place.get('name') or ('Enemy name unavailable' if kind=='enemy_lot' else 'Treasure pickup')
            method='Event reward' if place.get('source_type')=='event_reward' else 'Enemy drop' if kind=='enemy_lot' else 'Treasure pickup'
            add(method,label,acquisition,[place])
    for group in groups.values():
        group['area_names']=sorted({p['area_name'] for p in group['placements'] if p.get('area_name')})
    return {'schema':'questlog.erv-acquisition-display.v1','rows':list(groups.values()),
            'unresolved_sources':[{'source_type':key,'count':value} for key,value in sorted(unresolved.items())],
            'character_loadout_references':loadouts,
            'limitations':['Area names are unavailable where the supplied map evidence contains only map IDs and coordinates.']}


def acquisition_summary(source,index=None,*,details=None):
    """Compact list/API fields drawn from the same verified item-page methods."""
    details=acquisition_details(source,index) if details is None else details
    entries=[];seen=set()
    for row in details['rows']:
        key=(row['source_label'],row['label'])
        if key in seen:continue
        seen.add(key)
        prefix={'Enemy drop':'Dropped by ','Shop':'Sold by ','Starting class':'Starting equipment: '}.get(row['source_label'],'')
        entries.append({'method':row['source_label'],'name':row['label'],
            'summary':prefix+row['label'],'areas':row['area_names']})
    summary='; '.join(row['summary'] for row in entries[:2])
    if len(entries)>2:summary+=' · +'+str(len(entries)-2)+' more sources'
    return {'has_player_acquisition':bool(entries),'location_verified':False,
        'location_summary':summary or 'Location not confirmed',
        'acquisition_sources':entries,'acquisition_source_count':len(entries),
        'has_named_area':any(row['areas'] for row in entries)}
