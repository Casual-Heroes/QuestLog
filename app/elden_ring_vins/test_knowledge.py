"""Vins-only player projections and source-backed calculation regressions."""
from unittest.mock import patch
from django.test import SimpleTestCase

from .release import records,record,stored_records
from .knowledge import class_rows,magic_rows,enrich_record
from .calculator import analyze_weapon,weapon_variants,validate_fixtures
from .encounters import encounter_evidence


class VinsKnowledgeTests(SimpleTestCase):
    @patch('app.elden_ring_vins.localization.class_text', return_value=None)
    def test_classes_have_actual_menu_joins_not_vanilla_labels_or_defaults(self, _text):
        class_rows.cache_clear()
        self.addCleanup(class_rows.cache_clear)
        rows=class_rows()
        self.assertEqual(len(rows),15)
        self.assertEqual({r['id'] for r in rows},set(range(2000,2015)))
        one=next(r for r in rows if r['id']==2000)
        self.assertEqual(one['source_rows']['CharaInitParam'],3102)
        self.assertEqual(one['vigor'],15);self.assertEqual(one['dexterity'],16)
        self.assertEqual(one['level'],10)
        self.assertEqual(one['name_status'],'localized_name_unavailable')
        self.assertIn('(source label)',one['name'])
        self.assertTrue(any(r['slot']=='rh1' and r['name'] for r in one['starting_equipment']))
        self.assertEqual(record(one['stable_id'])['level'],10)
        self.assertTrue(all(item['status']=='resolved' for row in rows for item in row['starting_equipment']))
        preset=next(item for row in rows for item in row['starting_equipment'] if item['source_row_id']==9800925)
        self.assertEqual(preset['source_kind'],'EquipParamCustomWeapon')
        self.assertEqual(preset['stable_id'],'erv:weapon:4000000')
        self.assertEqual(preset['source_gem_id'],10000)

    def test_spells_keep_source_costs_requirements_and_acquisition_identity(self):
        rows=magic_rows();self.assertEqual(len(rows),219)
        self.assertTrue(all('[NPC:' not in r['name'] and r['player_facing'] for r in rows))
        self.assertNotIn(2050010,{r['id'] for r in rows})
        self.assertNotIn(53013,{r['id'] for r in rows})
        one=next(r for r in rows if r['magic_id']==4000)
        self.assertEqual(one['name'],'Glintstone Pebble')
        self.assertEqual(one['fp_cost'],7);self.assertEqual(one['slots'],1)
        self.assertEqual(one['requirements'],{'int':0,'fai':0,'arc':0})
        self.assertEqual(one['acquisition_status'],'matched_source_item')
        self.assertEqual(one['reference_targets'][0]['row_id'],10400000)
        self.assertFalse(one['calculation_support'])
        self.assertEqual(record(one['stable_id'])['magic_id'],4000)
        returned=record(one['stable_id'])
        returned['requirements']['int']=999
        self.assertEqual(record(one['stable_id'])['requirements']['int'],0)

    def test_original_records_are_preserved_and_new_categories_have_distinct_ids(self):
        for kind,count in [('weapons',464),('armor',620),('talismans',127),('goods',1743),('bosses',257),('npcs',366)]:
            self.assertEqual(len(stored_records(kind)),count)
        rows=records()
        self.assertEqual(len(rows),len({r['stable_id'] for r in rows}))
        self.assertTrue(all(r['game']=='erv' and r['stable_id'].startswith('erv:') for r in rows))
        self.assertEqual(len(records('tears')),32)
        self.assertEqual(len(records('weapons')),478)
        self.assertEqual(len(records('armor')),630)
        self.assertEqual(len(records('talismans')),131)
        self.assertTrue(all(r['source_rows']['EquipParamGoods'] for r in records('spirits')))

    def test_variants_are_actual_origin_joins_and_status_has_its_own_evidence(self):
        variants=weapon_variants()[1000000]
        self.assertEqual(variants['Blood']['weapon_id'],1001100)
        self.assertNotIn('[NPC]',variants)
        base=analyze_weapon(1000000,25,{'arcane':40})
        blood=analyze_weapon(1000000,25,{'arcane':40},'Blood')
        self.assertEqual(base['status_buildup'],{})
        self.assertGreater(blood['status_buildup']['bleed'],blood['base_status_buildup']['bleed'])
        self.assertTrue(blood['status_evidence'])
        self.assertIsNone(blood['hits_to_proc'])
        self.assertNotEqual(blood['source_rows']['EquipParamWeapon'],base['source_rows']['EquipParamWeapon'])
        with self.assertRaises(ValueError):analyze_weapon(1000000,25,{},'Frenzied')
        self.assertEqual(validate_fixtures()['fixtures_passed'],8)

    def test_every_published_boss_has_source_mapped_base_profile(self):
        bosses=records('bosses')
        for boss in bosses:
            with self.subTest(boss=boss['stable_id']):
                value=encounter_evidence(boss['stable_id'])
                self.assertTrue(value['phases'])
                self.assertFalse(value['coverage']['effective_matchup_calculated'])
                self.assertEqual(value['unresolved'],[])
                self.assertTrue(all(type(p['npc_param_id']) is int for p in value['phases']))
        # Full conditions/reward/effect evidence is retained for API field paging.
        value=enrich_record(record(bosses[0]['stable_id']))
        self.assertIn('encounter_evidence',value)

    def test_unmapped_runtime_phase_is_preserved_without_borrowing_base_stats(self):
        boss={'stable_id':'erv:boss:fixture','name':'Fixture','npc_param_ids':[123],
              'exact_placements':[{'entity_id':10,'npc_param_id':123}],'phase_contract_ids':['contract']}
        contract={'encounter_id':'contract','phases':[{'ordinal':2,'combat_entity_id':999,
            'name':'Unmapped second phase','combat_profile_status':'requires_proxy_resolution'}]}
        with patch('app.elden_ring_vins.encounters.stored_record',return_value=boss),patch('app.elden_ring_vins.encounters._contract',return_value=contract),patch('app.elden_ring_vins.encounters.npc_fields',return_value={'hp':500}):
            value=encounter_evidence(boss['stable_id'])
        self.assertEqual(value['unresolved'][0]['entity_id'],999)
        self.assertEqual(value['phases'][0]['ordinal'],1)
        self.assertIn('not_complete_phase_model',value['phases'][0]['profile_source'])

    def test_foreign_and_unpublished_bosses_cannot_enter_profile_resolver(self):
        for identity in ('err:boss:123','erv:boss:does-not-exist'):
            with self.assertRaises(ValueError):encounter_evidence(identity)

    def test_shared_contract_uses_exact_primary_actor_not_another_boss_health_pool(self):
        from .catalog import catalog_rows
        from .param_decode import decoded_row
        beasts=[r for r in catalog_rows('bosses') if r['name']=='Elden Beast']
        self.assertTrue(beasts)
        for beast in beasts:
            source=record(beast['stable_id'])
            primary=next(p for p in beast['vins_base_phases'] if p['primary_for_record'])
            self.assertEqual(primary['entity_id'],source['entity_id'])
            self.assertEqual(beast['combat']['hp'],decoded_row('NpcParam',primary['npc_param_id'])['fields']['hp'])

    def test_runtime_entity_resolution_retains_binding_provenance(self):
        giant=next(r for r in records('bosses') if r['name']=='Fire Giant')
        phases=encounter_evidence(giant['stable_id'])['phases']
        phase=next(p for p in phases if p.get('entity_id')==1052520801)
        self.assertEqual(phase['entity_binding']['npc_param_id'],47600050)
        self.assertEqual(phase['entity_binding']['map_id'],'m60_13_13_02')
