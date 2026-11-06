"""Manifest-pinned player reference release, independent of ER/ERR state."""
import gzip
import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]/'runtime_data/elden_ring_vins'
CATEGORIES={'weapons':'Weapons','armor':'Armor','talismans':'Talismans','goods':'Items & Goods',
            'ashes':'Ashes of War','bosses':'Bosses','npcs':'NPCs & Dialogue'}


@lru_cache(maxsize=1)
def release():
    pointer=json.loads((ROOT/'active.json').read_text())
    key=pointer['release_id']
    if not re.fullmatch(r'erv-1\.9\.1-[a-f0-9]{12}',key):raise ValueError('Invalid Vins release')
    path=ROOT/'releases'/key
    raw=(path/'index.json.gz').read_bytes()
    if hashlib.sha256(raw).hexdigest()!=pointer['index_sha256']:raise ValueError('Vins index checksum mismatch')
    payload=json.loads(gzip.decompress(raw))
    if payload.get('game')!='erv' or payload.get('version')!='1.9.1':raise ValueError('Vins game/version mismatch')
    return path,payload


def records(category=None):
    rows=release()[1]['records']
    return [r for r in rows if category is None or r['type']==category]


def record(key):
    row=next((r for r in records() if r['stable_id']==key),None)
    if row is None:return None
    path,index=release();filename=hashlib.sha256(key.encode()).hexdigest()+'.json.gz'
    raw=(path/'records'/filename).read_bytes()
    if hashlib.sha256(raw).hexdigest()!=row['record_sha256']:raise ValueError('Vins record checksum mismatch')
    return json.loads(gzip.decompress(raw))


def location_page(key,offset=0,limit=25):
    data=record(key)
    if data is None:return None
    rows=data.get('location_records') or []
    return {'game':'erv','version':'1.9.1','record_id':key,'locations':rows[offset:offset+limit],
            'total':len(rows),'next_offset':offset+limit if offset+limit<len(rows) else None}
