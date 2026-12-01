"""Acquisition labels must be joined, never guessed from model or lot prefixes."""
from copy import deepcopy
from unittest.mock import patch
from django.template.loader import render_to_string
from django.test import SimpleTestCase
from .acquisitions import acquisition_details,acquisition_summary


class AcquisitionTests(SimpleTestCase):
    def setUp(self):
        self.place={'status':'verified','source_type':'enemy_lot','name':'Verified Knight',
                    'lot_ids':[10],'map_id':'m16_00_00_00','local_xyz':[1,2,3],'area_name':None}
        self.index={'locations':{'location':self.place},'shops':{},'classes':{}}
        self.acquisition={'source_type':'enemy_lot','lot_id':10,'quantity':1}
        self.source={'acquisitions':[self.acquisition,self.acquisition],
                     'location_records':[{'location_id':'location','evidence':{'lot_ids':[10]}}]}

    def test_duplicate_lots_group_by_named_actor_keep_source_evidence(self):
        result=acquisition_details(self.source,self.index)
        self.assertEqual(len(result['rows']),1)
        row=result['rows'][0]
        self.assertEqual(row['label'],'Verified Knight')
        self.assertEqual(row['source_label'],'Enemy drop')
        self.assertEqual(len(row['placements']),1)
        self.assertIsNone(row['placements'][0]['area_name'])
        self.assertEqual(result['unresolved_sources'],[])
        self.assertEqual(self.source['acquisitions'],[self.acquisition,self.acquisition])

    def test_exporter_edge_cannot_override_actual_actor_lot(self):
        index=deepcopy(self.index);index['locations']['location']['lot_ids']=[11]
        result=acquisition_details(self.source,index)
        self.assertEqual(result['rows'],[])
        self.assertEqual(result['unresolved_sources'][0]['count'],2)

    def test_dummy_actor_does_not_become_a_named_drop(self):
        index=deepcopy(self.index);index['locations']['location']['status']='unresolved'
        self.assertEqual(acquisition_details(self.source,index)['rows'],[])

    def test_shop_and_starting_class_require_independent_exact_bindings(self):
        source={'acquisitions':[{'source_type':'shop','row_id':101,'price':700},
                 {'source_type':'character_loadout','chara_init_id':3102},
                 {'source_type':'character_loadout','chara_init_id':9999}],
                'location_records':[{'location_type':'merchant','name':'False merchant'}]}
        index={'locations':{},'shops':{'101':[{'name':'Verified seller','placements':[],
            'url':'/soulslike/database/elden-ring-vins/npcs/fixture/'}]},
            'classes':{'3102':[{'name':'Sword Dancer','url':'/soulslike/database/elden-ring-vins/classes/fixture/'}]}}
        result=acquisition_details(source,index)
        self.assertEqual([r['label'] for r in result['rows']],['Verified seller','Sword Dancer'])
        self.assertEqual(result['character_loadout_references'],1)
        self.assertEqual(result['rows'][0]['description'],'Price 700')

    def test_template_names_enemy_once_and_escapes_untrusted_text(self):
        result=acquisition_details(self.source,self.index)
        result['rows'][0]['label']='<script>bad</script>'
        html=render_to_string('questlog_web/partials/vins_acquisitions.html',{'item':{'vins_acquisition_details':result}})
        self.assertIn('&lt;script&gt;',html)
        self.assertNotIn('<script>',html)
        self.assertEqual(html.count('Enemy drop'),1)
        self.assertIn('Area details aren’t available yet.',html)
        self.assertNotIn('source location',html)
        self.assertNotIn('Local position',html)

    def test_enriched_api_record_retains_original_and_resolved_acquisition(self):
        from .knowledge import enrich_record
        source={**self.source,'stable_id':'erv:armor:fixture'}
        with patch('app.elden_ring_vins.acquisitions.source_index',return_value=self.index):
            result=enrich_record(source)
        self.assertEqual(result['acquisitions'],source['acquisitions'])
        self.assertEqual(result['acquisition_details']['rows'][0]['label'],'Verified Knight')
        self.assertEqual(result['location_summary'],'Dropped by Verified Knight')
        self.assertTrue(result['has_player_acquisition'])

    def test_promoted_starting_item_does_not_need_a_fabricated_drop(self):
        source={'stable_id':'erv:weapon:43510000','acquisitions':[]}
        index={'locations':{},'shops':{},'starting_items':{source['stable_id']:[
            {'name':'Hunter','url':'/soulslike/database/elden-ring-vins/classes/hunter/','class_id':'erv:class:2009'}]}}
        result=acquisition_details(source,index)
        self.assertEqual(result['rows'][0]['source_label'],'Starting class')
        self.assertEqual(result['rows'][0]['label'],'Hunter')
        self.assertEqual(result['rows'][0]['placements'],[])

    def test_event_area_reward_is_not_an_exact_pickup_or_guessed_boss_drop(self):
        source={'acquisitions':[{'source_type':'map_lot','lot_id':90,'quantity':1}],
            'map_area_locations':[{'lot_id':90,'map_id':'m60_47_38_00','event_id':123,
                'classification':'exact_event_map_dynamic_reward'}]}
        result=acquisition_details(source,{'locations':{},'shops':{}})
        self.assertEqual(result['rows'][0]['source_label'],'Event reward')
        placement=result['rows'][0]['placements'][0]
        self.assertIsNone(placement['local_xyz'])
        self.assertEqual(placement['map_id'],'m60_47_38_00')
        self.assertEqual(result['unresolved_sources'],[])

    def test_missing_location_has_one_plain_message_not_internal_explanations(self):
        details={'rows':[],'unresolved_sources':[{'source_type':'enemy_lot','count':2}],
                 'character_loadout_references':4}
        html=render_to_string('questlog_web/partials/vins_acquisitions.html',{'item':{'vins_acquisition_details':details}})
        self.assertIn('We don’t have a confirmed location for this item yet.',html)
        self.assertEqual(html.count('<p '),1)
        for text in ('binding','actor','loadout','evidence','resolved','incomplete'):
            self.assertNotIn(text,html)

    def test_list_summary_uses_named_sources_without_claiming_a_map_location(self):
        result=acquisition_summary(self.source,self.index)
        self.assertTrue(result['has_player_acquisition'])
        self.assertEqual(result['location_summary'],'Dropped by Verified Knight')
        self.assertEqual(result['acquisition_source_count'],1)
        self.assertFalse(result['has_named_area'])
        self.assertFalse(result['location_verified'])

    def test_unresolved_summary_does_not_claim_no_pickup_exists(self):
        result=acquisition_summary(self.source,{'locations':{},'shops':{}})
        self.assertFalse(result['has_player_acquisition'])
        self.assertEqual(result['location_summary'],'Location not confirmed')

    def test_exact_placed_actor_lot_can_recover_an_omitted_item_location_edge(self):
        source={'acquisitions':[self.acquisition],'location_records':[]}
        index={'locations':{},'shops':{},'enemy_lots':{'10':[self.place]}}
        result=acquisition_details(source,index)
        self.assertEqual(result['rows'][0]['label'],'Verified Knight')
        self.assertEqual(result['rows'][0]['placements'][0]['map_id'],'m16_00_00_00')
        self.assertEqual(result['unresolved_sources'],[])
        index['enemy_lots']['10'][0]={**self.place,'lot_ids':[11]}
        self.assertEqual(acquisition_details(source,index)['rows'],[])
