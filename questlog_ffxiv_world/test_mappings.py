"""Typed mapping evidence remains static even when all candidate joins agree."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from . import mappings
from .index import build as build_catalog,Catalog,WorldError
from .tests import fixture


class MappingTests(TestCase):
    def setUp(self):
        folder=TemporaryDirectory();self.addCleanup(folder.cleanup);self.root=Path(folder.name)
        quest=fixture('quest',65537);npc=fixture('event_npc',100)
        a=fixture('gathering',10);a.update(base_id=20,territory_id=1)
        b={**a,'row_id':11}
        self.rows=[('quest',quest),('event_npc',npc),('gathering',a),('gathering',b)]
        self.quest={'schema':'alfador.ffxiv.quest-work-binding-evidence.v1','game_version':'synthetic','language':'English',
            'sdk_sha256':'a'*64,'status':'static','native_game_reads':False,
            'wrapper_evidence':[{'narrows_to_ushort':True,'instructions':[{'opcode':'conv.u2'}]} for _ in range(3)],
            'reverse_rule':'literal candidates','candidate_mapping_count':1,'ambiguous':[],
            'representatives':{},'unknown_cases':{},'mappings':[{'work_id':1,'quest_row_id':65537}]}
        self.target={'schema':'alfador.ffxiv.target-binding-evidence.v1','game_version':'synthetic','language':'English',
            'native_game_reads':False,'status':'static','event_npc':{'shared_row_ids':[100],'coindexed_count':1},
            'battle_npc':{'status':'unsupported'},'unknown':{},
            'gathering_point':{'groups':[{'base_id':20,'points':[{'point_row_id':10,'territory_id':1},{'point_row_id':11,'territory_id':1}]}],'ambiguous_base_count':1}}

    def compile(self):
        raw=b''.join((json.dumps({'kind':kind,'record':row})+'\n').encode() for kind,row in self.rows)
        source=self.root/'records.jsonl';source.write_bytes(raw)
        result=build_catalog(source,self.root/'catalog.sqlite',expected_sha256=hashlib.sha256(raw).hexdigest(),
            release='fixture',game_version='synthetic',language='English')
        self.catalog=Catalog(result['path'],result['index_sha256'],game_version='synthetic',language='English')
        paths=[];hashes=[]
        for name,value in (('quest',self.quest),('target',self.target)):
            data=json.dumps(value).encode();path=self.root/(name+'.json');path.write_bytes(data);paths.append(path);hashes.append(hashlib.sha256(data).hexdigest())
        result=mappings.build(self.catalog,*paths,self.root/'mappings.sqlite',quest_sha256=hashes[0],target_sha256=hashes[1])
        return mappings.MappedCatalog(self.catalog,self.root/'mappings.sqlite',result['mapping_sha256'])

    def test_literal_quest_candidate_not_a_live_claim(self):
        value=self.compile().resolve_quest_work(1)
        self.assertEqual(value['status'],'static_candidate');self.assertFalse(value['native_live_mapping_verified'])
        self.assertEqual(value['candidates'][0]['record']['title'],'Synthetic Quest 65537')

    def test_absent_work_id_has_no_arithmetic_fallback(self):
        self.assertEqual(self.compile().resolve_quest_work(2)['status'],'unavailable')

    def test_zero_work_id_is_not_active_quest(self):
        with self.assertRaises(WorldError):self.compile().resolve_quest_work(0)

    def test_event_npc_coindexing_not_live_proof(self):
        result=self.compile().resolve_target('event_npc',100)
        self.assertEqual(result['status'],'static_candidate');self.assertFalse(result['native_live_mapping_verified'])

    def test_battle_base_id_not_name_row(self):
        result=self.compile().resolve_target('battle_npc',100)
        self.assertEqual((result['status'],result['candidates']),('unsupported',[]))

    def test_gathering_ambiguity_returns_all_candidates_not_first(self):
        result=self.compile().resolve_target('gathering_point',20)
        self.assertEqual((result['status'],result['candidate_count']),('ambiguous',2))
        self.assertEqual(len(result['candidates']),2)

    def test_quest_collision_is_explicit_ambiguity(self):
        self.rows.append(('quest',fixture('quest',131073)))
        self.quest['mappings'].append({'work_id':1,'quest_row_id':131073});self.quest['candidate_mapping_count']=2
        result=self.compile().resolve_quest_work(1)
        self.assertEqual((result['status'],result['candidate_count']),('ambiguous',2))

    def test_mismatched_release_refused(self):
        self.quest['language']='Japanese'
        with self.assertRaises(WorldError):self.compile()

    def test_false_native_verification_cannot_be_imported(self):
        self.target['native_game_reads']=True
        with self.assertRaises(WorldError):self.compile()

    def test_invalid_quest_relation_refused(self):
        self.quest['mappings'][0]['quest_row_id']=65538
        with self.assertRaises(WorldError):self.compile()

    def test_duplicate_literal_refused(self):
        self.quest['mappings']*=2;self.quest['candidate_mapping_count']=2
        with self.assertRaises(WorldError):self.compile()

    def test_gathering_territory_mismatch_refused(self):
        self.target['gathering_point']['groups'][0]['points'][0]['territory_id']=99
        with self.assertRaises(WorldError):self.compile()

    def test_mapping_mutation_invalidates_reader(self):
        value=self.compile()
        with value.path.open('ab') as stream:stream.write(b'x')
        with self.assertRaises(WorldError):value.resolve_quest_work(1)

    def test_existing_mapping_file_never_overwritten(self):
        self.compile()
        with self.assertRaises(WorldError):
            mappings.build(self.catalog,self.root/'quest.json',self.root/'target.json',self.root/'mappings.sqlite',
                quest_sha256=hashlib.sha256((self.root/'quest.json').read_bytes()).hexdigest(),
                target_sha256=hashlib.sha256((self.root/'target.json').read_bytes()).hexdigest())
