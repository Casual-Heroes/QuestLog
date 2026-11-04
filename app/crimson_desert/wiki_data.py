"""Pinned R11 archive helpers for explicit diagnostics, not player browsing."""
from functools import lru_cache
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import hashlib
import base64

ROOT=Path('/mnt/gamestoreage1/modding/crimsondesertmods/questlog-releases/3479-r11')
ARCHIVE_SHA256='58d612f84aa617f88bdcfaa7774121cec4a6400a87469ba166391973cbacc4d5'
MANIFEST_SHA256='ecc4cf975997da708fbf8e6b344a24fdffa76143c9eaa151939f2c5258527080'
SOURCE_DOMAINS=('action-points','buffs','character-appearances','character-equipment-bindings',
    'characters','condition-expressions','consumables','conversion-recipes','dialog-voices',
    'equipment-slot-groups','equipment','item-groups','items','knowledge-groups','knowledge',
    'map-icon-definitions','materials-all-packages','materials','missions','npc-functions',
    'quests','refinement-recipes','regions','skills','stages','status-definitions',
    'store-stock-3479','tools','raw-equipment','wiki-equipment','identity-map','acquisition',
    'acquisition-review','locations','equipment-families','quest-location-review')


@lru_cache(maxsize=1)
def metadata():
    data=json.loads((ROOT/'runtime/metadata.json').read_text())
    receipt=json.loads((ROOT/'installation.json').read_text())
    if (data['build']!='1.0.0.3479' or data['revision']!='r11'
            or data['source_manifest_sha256']!=MANIFEST_SHA256
            or receipt['archive_sha256']!=ARCHIVE_SHA256):
        raise ValueError('Crimson Desert release identity mismatch')
    return data


def source_page(domain,query='',limit=25,offset=0,package='all'):
    if domain not in metadata()['domains']:raise ValueError('Unknown source domain')
    terms=re.findall(r'\w+',str(query),flags=re.UNICODE)[:12]
    where='domain=?';params=[domain]
    if package not in ('base','dlc/dlc_01','all'):raise ValueError('Unknown source package')
    if package!='all':where+=' AND identity LIKE ?';params.append(package+':%')
    if terms:
        where+=' AND rowid IN (SELECT rowid FROM search_index WHERE search_index MATCH ?)'
        params.append(' AND '.join('"'+t+'"' for t in terms))
    with closing(sqlite3.connect((ROOT/'runtime/evidence.sqlite3').as_uri()+'?mode=ro&immutable=1',uri=True,timeout=2)) as db:
        db.execute('PRAGMA query_only=ON')
        total=db.execute('SELECT count(*) FROM records WHERE '+where,params).fetchone()[0]
        found=db.execute('SELECT position,identity,name,length(payload),CASE WHEN length(payload)<=4096 THEN payload END FROM records WHERE '+where+' ORDER BY position LIMIT ? OFFSET ?',
            [*params,max(1,min(int(limit),100)),max(0,int(offset))]).fetchall()
    return [{**(json.loads(row[4]) if row[4] is not None else {
        'name':row[2],'source_identity':row[1],'source_characters':row[3],
        'record_content_status':'chunked','record_index':row[0],
        'record_parts_query':{'record_index':row[0],'part':0},
        'description':'Full decoded source record is available through bounded record parts.'}),
        '_questlog_record_index':row[0],'_questlog_source_identity':row[1]} for row in found],total


def source_public_id(identity):
    return 'source-'+base64.urlsafe_b64encode(str(identity).encode()).decode().rstrip('=')


def source_part(domain,position,part=0):
    if domain not in metadata()['domains'] or not 0<=position<metadata()['domains'][domain] or not 0<=part<4096:raise ValueError('Invalid source selector')
    with closing(sqlite3.connect((ROOT/'runtime/evidence.sqlite3').as_uri()+'?mode=ro&immutable=1',uri=True,timeout=2)) as db:
        found=db.execute('SELECT identity,length(payload),substr(payload,?,16000) FROM records WHERE domain=? AND position=?',
            (part*16000+1,domain,position)).fetchone()
    if not found or part>=max(1,(found[1]+15999)//16000):raise ValueError('Source record part not found')
    return {'schema':'questlog.crimson-desert.source-record-part.v1','release':'1.0.0.3479',
        'revision':'r11','domain':domain,'record_index':position,'source_identity':found[0],
        'source_characters':found[1],'part':part,'part_count':max(1,(found[1]+15999)//16000),
        'next_part':part+1 if (part+1)*16000<found[1] else None,
        'encoding':'Concatenate JSON text chunks in part order, then parse JSON.',
        'chunk':found[2],'chunk_sha256':hashlib.sha256(found[2].encode()).hexdigest(),
        'source_manifest_sha256':MANIFEST_SHA256}


def source_record(domain,position):
    if domain not in metadata()['domains']:return None
    with closing(sqlite3.connect((ROOT/'runtime/evidence.sqlite3').as_uri()+'?mode=ro&immutable=1',uri=True,timeout=2)) as db:
        value=db.execute('SELECT name,length(payload),CASE WHEN length(payload)<=64000 THEN payload END FROM records WHERE domain=? AND position=?',(domain,int(position))).fetchone()
    if not value:return None
    return json.loads(value[2]) if value[2] is not None else {'name':value[0],
        'record_content_status':'chunked','source_characters':value[1],
        'full_record_url':f'/api/v1/corvus/crimson-desert/{domain}/?record_index={int(position)}&part=0'}


def source_position(domain,public_id):
    if domain not in metadata()['domains'] or not re.fullmatch(r'source-[A-Za-z0-9_-]{2,150}',public_id):return None
    try:
        token=public_id[7:];identity=base64.urlsafe_b64decode(token+'='*(-len(token)%4)).decode('utf-8')
    except (ValueError,UnicodeError):return None
    if source_public_id(identity)!=public_id:return None
    with closing(sqlite3.connect((ROOT/'runtime/evidence.sqlite3').as_uri()+'?mode=ro&immutable=1',uri=True,timeout=2)) as db:
        matches=db.execute('SELECT position FROM records WHERE domain=? AND identity=? LIMIT 2',(domain,identity)).fetchall()
    return matches[0][0] if len(matches)==1 else None


def source_card(domain,row):
    def text(value):
        return str(value.get('en') or value.get('default') or '') if isinstance(value,dict) else str(value or '')
    key=str(row.get('key') or row.get('id') or '')
    identity=row.get('_questlog_source_identity') or str(row.get('package') or 'base')+':'+key
    return {'id':source_public_id(identity),
        'name':text(row.get('name') or row.get('item_name')) or text(row.get('internal_name')) or domain+' '+key,
        'description':text(row.get('description') or row.get('item_desc')),
        'equip_type':domain,'rarity':'Source record','item_class':domain,
        'package':row.get('package'),'source_key':key,'source_record':row,
        'slots':(),'stats_by_tier':(),'details':('Decoded source; runtime semantics may be unresolved.',)}


class SourceSequence:
    """Django pagination backed by indexed count/slice, not a corpus-sized list."""
    def __init__(self,domain,query='',package='all'):
        self.domain=domain;self.query=query;self.package=package
        _,self.count=source_page(domain,query,limit=1,package=package)
    def __len__(self):return self.count
    def __getitem__(self,value):
        if not isinstance(value,slice):raise TypeError('Slices only')
        records,_=source_page(self.domain,self.query,limit=value.stop-value.start,offset=value.start,package=self.package)
        return [source_card(self.domain,row) for row in records]


@lru_cache(maxsize=8)
def small_feed(name):
    allowed={'wiki-identity-map.jsonl','wiki-acquisition.jsonl','wiki-equipment-families.jsonl'}
    if name not in allowed:raise ValueError('Unknown wiki relationship feed')
    with (ROOT/'site'/name).open() as f:return tuple(json.loads(line) for line in f if line.strip())


def public_id(variant):
    package,_,key=str(variant).rpartition(':')
    return key if package.startswith('base:') else 'dlc_01-'+key
