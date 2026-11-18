"""Immutable, typed static mapping evidence. Never native-character attestation."""
from collections import defaultdict
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from urllib.parse import quote

from .index import require, decode, digest, WorldError

SCHEMA='questlog.ffxiv-world-mappings.v1'
LEVEL='static_catalog_candidate_not_native_verified'


def integer(value,zero=False):
    require(type(value) is int and (0 if zero else 1)<=value<=4294967295,'invalid_mapping_identity')
    return value


def read(path,expected):
    path=Path(path)
    require(path.is_file() and not path.is_symlink() and path.stat().st_size<=8*1024*1024,'invalid_mapping_source')
    raw=path.read_bytes()
    require(hashlib.sha256(raw).hexdigest()==expected,'mapping_source_hash_mismatch')
    value=decode(raw)
    require(isinstance(value,dict),'invalid_mapping_source')
    return value


def build(catalog,quest_source,target_source,destination,*,quest_sha256,target_sha256):
    q,t=read(quest_source,quest_sha256),read(target_source,target_sha256)
    for value,schema in ((q,'alfador.ffxiv.quest-work-binding-evidence.v1'),(t,'alfador.ffxiv.target-binding-evidence.v1')):
        require(value.get('schema')==schema and value.get('game_version')==catalog.metadata['game_version']
            and value.get('language')==catalog.metadata['language'] and value.get('native_game_reads') is False,'mapping_release_mismatch')
    require(set(q)=={'schema','game_version','language','sdk_sha256','status','native_game_reads','wrapper_evidence',
        'reverse_rule','candidate_mapping_count','ambiguous','representatives','unknown_cases','mappings'},'invalid_quest_mapping_fields')
    require(set(t)=={'schema','game_version','language','native_game_reads','status','event_npc','battle_npc','gathering_point','unknown'},'invalid_target_mapping_fields')
    wrappers=q['wrapper_evidence']
    require(isinstance(wrappers,list) and len(wrappers)==3 and all(isinstance(v,dict)
        and v.get('narrows_to_ushort') is True and isinstance(v.get('instructions'),list)
        and any(i.get('opcode')=='conv.u2' for i in v['instructions'] if isinstance(i,dict)) for v in wrappers),'wrapper_evidence_required')
    quests={row[0] for row in catalog._query("SELECT row_id FROM records WHERE kind='quest'")}
    npc_ids={row[0] for row in catalog._query("SELECT row_id FROM records WHERE kind='event_npc'")}
    points={row[0]:decode(row[1]) for row in catalog._query("SELECT row_id,document FROM records WHERE kind='gathering'")}
    relations=set();quest_groups=defaultdict(set)
    require(isinstance(q['mappings'],list) and len(q['mappings'])<=65535
        and type(q['candidate_mapping_count']) is int and len(q['mappings'])==q['candidate_mapping_count'],'mapping_count_mismatch')
    for row in q['mappings']:
        require(isinstance(row,dict) and set(row)=={'work_id','quest_row_id'},'invalid_quest_mapping_row')
        work,quest=integer(row['work_id']),integer(row['quest_row_id'])
        require(work<=65535 and quest in quests and work==(quest & 65535),'mapping_catalog_mismatch')
        relation=('quest',work,quest)
        require(relation not in relations,'duplicate_mapping_row')
        relations.add(relation);quest_groups[work].add(quest)
    npc=t['event_npc'];gather=t['gathering_point']
    require(isinstance(npc,dict) and isinstance(npc.get('shared_row_ids'),list)
        and len(npc['shared_row_ids'])<=100000 and type(npc.get('coindexed_count')) is int
        and len(npc['shared_row_ids'])==npc['coindexed_count'],'invalid_event_npc_evidence')
    seen=set()
    for item in npc['shared_row_ids']:
        integer(item);require(item in npc_ids and item not in seen,'mapping_catalog_mismatch');seen.add(item)
        relations.add(('event_npc',item,item))
    require(isinstance(gather,dict) and isinstance(gather.get('groups'),list) and len(gather['groups'])<=10000,'invalid_gathering_evidence')
    seen_bases=set();seen_points=set();ambiguous_bases=0
    for group in gather['groups']:
        require(isinstance(group,dict) and set(group)=={'base_id','points'} and isinstance(group['points'],list)
            and 1<=len(group['points'])<=10000,'invalid_gathering_group')
        base=integer(group['base_id'],zero=True)
        require(base not in seen_bases,'duplicate_mapping_row');seen_bases.add(base)
        if len(group['points'])>1:ambiguous_bases+=1
        for item in group['points']:
            require(isinstance(item,dict) and set(item)=={'point_row_id','territory_id'},'invalid_gathering_point')
            point=integer(item['point_row_id']);territory=integer(item['territory_id'],zero=True)
            require(point in points and point not in seen_points and points[point]['base_id']==base
                and points[point]['territory_id']==territory,'mapping_catalog_mismatch')
            seen_points.add(point);relations.add(('gathering_point',base,point))
    require(gather.get('ambiguous_base_count')==ambiguous_bases,'mapping_count_mismatch')
    destination=Path(destination)
    require(destination.suffix=='.sqlite' and destination.parent.is_dir() and not destination.exists()
        and not destination.is_symlink(),'new_mapping_destination_required')
    metadata={'schema':SCHEMA,'game_version':catalog.metadata['game_version'],'language':catalog.metadata['language'],
        'catalog_sha256':digest(catalog.path),'catalog_source_sha256':catalog.metadata['source_sha256'],
        'quest_evidence_sha256':quest_sha256,'target_evidence_sha256':target_sha256,
        'evidence_level':LEVEL,'native_live_mapping_verified':False,'quest_candidates':len(q['mappings']),
        'ambiguous_quest_work_ids':sum(len(v)>1 for v in quest_groups.values()),
        'event_npc_candidates':len(seen),'gathering_relations':len(seen_points),'ambiguous_gathering_bases':ambiguous_bases,
        'unsupported':['battle_npc','reached_dialogue','story_frontier','rare_duration_units','spawn','personal_access']}
    descriptor,temporary=tempfile.mkstemp(prefix='.ffxiv-mappings-',dir=destination.parent);os.close(descriptor)
    temporary=Path(temporary)
    try:
        with closing(sqlite3.connect(temporary)) as db,db:
            db.executescript('CREATE TABLE meta(document TEXT NOT NULL); CREATE TABLE mappings(kind TEXT NOT NULL,key_id INTEGER NOT NULL,row_id INTEGER NOT NULL,PRIMARY KEY(kind,key_id,row_id));')
            db.executemany('INSERT INTO mappings VALUES(?,?,?)',sorted(relations))
            db.execute('INSERT INTO meta VALUES(?)',(json.dumps(metadata,sort_keys=True),))
        with temporary.open('rb') as stream:os.fsync(stream.fileno())
        temporary.chmod(0o644);os.link(temporary,destination)
        return {'status':'static_mappings_built_not_activated','mapping_sha256':digest(destination),**metadata}
    finally:
        temporary.unlink(missing_ok=True)


class MappedCatalog:
    def __init__(self,catalog,path,expected_sha256):
        self.catalog=catalog;self.path=Path(path)
        require(self.path.is_file() and not self.path.is_symlink() and self.path.stat().st_size<=32*1024*1024
            and digest(self.path)==expected_sha256,'mapping_index_hash_mismatch')
        self.signature=self._signature()
        self.metadata=decode(self._query('SELECT document FROM meta')[0][0])
        require(self.metadata.get('schema')==SCHEMA and self.metadata.get('native_live_mapping_verified') is False
            and self.metadata.get('evidence_level')==LEVEL and self.metadata['game_version']==catalog.metadata['game_version']
            and self.metadata['language']==catalog.metadata['language'] and self.metadata['catalog_sha256']==digest(catalog.path),'mapping_release_mismatch')

    def _signature(self):
        stat=self.path.stat();return stat.st_dev,stat.st_ino,stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns

    def check(self):
        require(not self.path.is_symlink() and self._signature()==self.signature,'immutable_mapping_changed')
        self.catalog._check()

    def _query(self,sql,args=()):
        self.check()
        with closing(sqlite3.connect('file:'+quote(str(self.path.resolve()),safe='/')+'?mode=ro&immutable=1',uri=True)) as db:
            db.execute('PRAGMA query_only=ON');db.execute('PRAGMA trusted_schema=OFF')
            db.set_progress_handler(lambda: 1 if __import__('time').monotonic()>deadline else 0,1000)
            deadline=__import__('time').monotonic()+1
            return db.execute(sql,args).fetchall()

    def record(self,*args,**kwargs):
        self.check();return self.catalog.record(*args,**kwargs)

    def search(self,*args,**kwargs):
        self.check();return self.catalog.search(*args,**kwargs)

    def _resolve(self,kind,identity,record_kind):
        self.check();integer(identity)
        count=self._query('SELECT count(*) FROM mappings WHERE kind=? AND key_id=?',(kind,identity))[0][0]
        ids=self._query('SELECT row_id FROM mappings WHERE kind=? AND key_id=? ORDER BY row_id LIMIT 25',(kind,identity))
        return {'schema':'questlog.ffxiv-world-mapping.v1','status':'ambiguous' if count>1 else 'static_candidate' if count else 'unavailable',
            'evidence_level':LEVEL,'native_live_mapping_verified':False,'candidate_count':count,
            'candidates':[self.catalog.record(record_kind,row[0]) for row in ids],
            'truncated':count>25,'personal_progress':None,'limitation':'A static candidate is not a verified live quest or target.'}

    def resolve_quest_work(self,work_id):
        require(type(work_id) is int and 0<work_id<=65535,'invalid_work_id')
        return self._resolve('quest',work_id,'quest')

    def resolve_target(self,kind,base_id):
        require(kind in ('event_npc','battle_npc','gathering_point'),'invalid_target');integer(base_id)
        if kind=='battle_npc':
            return {'schema':'questlog.ffxiv-world-mapping.v1','status':'unsupported','evidence_level':LEVEL,
                'native_live_mapping_verified':False,'candidate_count':0,'candidates':[],'truncated':False,
                'personal_progress':None,'limitation':'BaseId alone does not identify BNpcName.'}
        return self._resolve(kind,base_id,'event_npc' if kind=='event_npc' else 'gathering')
