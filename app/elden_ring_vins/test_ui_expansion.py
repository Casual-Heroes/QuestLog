"""Read-only UI adapters: isolated evidence fixtures, never a test database."""
import json
from pathlib import Path
from unittest.mock import patch

from django.http import HttpResponse
from django.template.loader import get_template, render_to_string
from django.test import RequestFactory, SimpleTestCase, override_settings

from . import catalog, planner


def display_row(category, identity, **values):
    return {'stable_id':'erv:'+identity,'id':1,'type':category,'name':'Source '+category,
            'description':'Source description','detail_url':catalog.ROOT_URL+category+'/abc/',
            'location_count':0,**values}


CLASS=display_row('classes','class:1',level=9,**{key:10 for key in planner.ATTRIBUTES})
SPELL=display_row('spells','spell:1',magic_type='Sorcery',fp_cost=0,stamina_cost=15,slots=2,
                  requirements={'int':12,'fai':0,'arc':0},reference_targets=[{'row_id':42}],
                  calculation_support=False)
PHASE={'ordinal':2,'name':'Unresolved phase','hp':None,'stance':None,
       'unresolved_reason':'Missing combat NPC join','status_resistance':{},'defenses':[],'negation':[]}
EVIDENCE={'phases':[PHASE],'contracts':[{'healthbars':[{'entity_id':123}]}],
          'coverage':{'resolved':0,'unresolved':1},'source_hashes':{'contract':'fixture-source-hash'}}


@override_settings(CACHES={'default':{'BACKEND':'django.core.cache.backends.locmem.LocMemCache'}})
class VinsUIExpansionTests(SimpleTestCase):
    def setUp(self):
        self.factory=RequestFactory()
        catalog.catalog_rows.cache_clear()
        self.addCleanup(catalog.catalog_rows.cache_clear)

    def request(self, values=None):
        request=self.factory.get('/',values or {});request.web_user=None
        return request

    def test_navigation_includes_all_new_categories_and_vins_urls(self):
        with patch.object(catalog,'records',return_value=[]),patch.object(catalog,'render',return_value=HttpResponse()) as render:
            catalog.database(self.request())
        sections=render.call_args.args[2]['database_sections']
        self.assertTrue({'classes','spells','affinities','tears','spirits'}<={row['key'] for row in sections})
        self.assertTrue(all(row['href'].startswith(catalog.ROOT_URL) for row in sections))

    def test_all_new_categories_preserve_knowledge_fields_and_exact_urls(self):
        for category in ('classes','spells','affinities','tears','spirits'):
            source=SPELL if category=='spells' else display_row(category,category+':1',level=9)
            with self.subTest(category=category),patch.object(catalog,'records',return_value=[source]),patch.object(catalog,'record',return_value=source):
                rows=catalog.catalog_rows(category)
                self.assertEqual(rows[0]['detail_url'],source['detail_url'])
                response=catalog.catalog_api(self.request(),category)
                self.assertEqual(json.loads(response.content)[category][0]['stable_id'],source['stable_id'])
                self.assertEqual(response['Cache-Control'],'private, no-store')
        spell=catalog.catalog_rows('spells')[0]
        self.assertEqual(spell['fp_cost'],0)
        self.assertEqual(spell['type'],'Sorcery')
        self.assertEqual(spell['reference_targets'],[{'row_id':42}])
        self.assertFalse(spell['calculation_support'])

    def test_class_defaults_real_base_attributes_and_level_without_equipping(self):
        with patch.object(planner,'records',side_effect=lambda category:[CLASS] if category=='classes' else []):
            context=planner.build_context(self.request({'class':CLASS['stable_id']}))
        self.assertEqual(context['level'],9)
        self.assertEqual(context['selected_equipment'],[])
        self.assertEqual(context['errors'],[])
        self.assertEqual({row['key']:row['value'] for row in context['attributes']},{key:10 for key in planner.ATTRIBUTES})

    def test_class_level_uses_class_level_plus_invested_attributes(self):
        with patch.object(planner,'records',side_effect=lambda category:[CLASS] if category=='classes' else []):
            response=planner.build_analysis(self.request({'class':CLASS['stable_id'],'strength':30}))
        self.assertEqual(json.loads(response.content)['level'],29)

    def test_below_class_base_is_explicitly_invalid(self):
        with patch.object(planner,'records',side_effect=lambda category:[CLASS] if category=='classes' else []):
            context=planner.build_context(self.request({'class':CLASS['stable_id'],'vigor':9}))
        self.assertIsNone(context['level'])
        self.assertIn('below the selected class',context['errors'][0])

    def test_foreign_class_does_not_fall_back_to_er(self):
        with patch.object(planner,'records',return_value=[]):
            context=planner.build_context(self.request({'class':'err:class:1'}))
        self.assertIsNone(context['selected_class'])
        self.assertIsNone(context['level'])
        self.assertTrue(context['errors'])

    def test_manual_attributes_do_not_invent_a_character_level(self):
        with patch.object(planner,'records',return_value=[]):
            context=planner.build_context(self.request({'strength':40}))
        self.assertIsNone(context['level'])

    def test_boss_api_keeps_unresolved_phases_and_rich_evidence(self):
        boss=display_row('bosses','boss:1')
        with patch.object(planner,'records',side_effect=lambda category:[boss] if category=='bosses' else []),patch('app.elden_ring_vins.boss_contracts.encounter_evidence',return_value=EVIDENCE,create=True):
            response=planner.build_analysis(self.request({'boss':boss['stable_id']}))
        result=json.loads(response.content)
        self.assertEqual(result['boss_evidence'],EVIDENCE)
        self.assertEqual(result['boss_phases'],[PHASE])

    def test_detail_has_class_planner_url_and_player_facing_spell_fields(self):
        source={**SPELL,'description':'<script>not markup</script>'}
        with patch.object(catalog,'record',return_value=source),patch.object(catalog,'render',return_value=HttpResponse()) as render:
            catalog.detail(self.request(),'spells',SPELL)
        item=render.call_args.args[2]['item']
        html=render_to_string('questlog_web/partials/vins_catalog_evidence.html',{'item':item,'entity_type':'spells'})
        self.assertIn('Spell damage is not simulated',html)
        self.assertIn('FP cost',html)
        self.assertNotIn('Reference Targets',html)
        self.assertNotIn('vins_reference_fields',item)
        self.assertNotIn('<script>',html)
        with patch.object(catalog,'record',return_value=CLASS),patch.object(catalog,'render',return_value=HttpResponse()) as render:
            catalog.detail(self.request(),'classes',CLASS)
        item=render.call_args.args[2]['item']
        self.assertIn('/builder/?class=erv%3Aclass%3A1',item['related_url'])

    def test_every_installed_class_detail_shows_player_fields_not_internal_dump(self):
        from django.template import Engine,Context
        engine=Engine(loaders=[('django.template.loaders.locmem.Loader',{
            'questlog_web/base_web.html':'{% block extra_css %}{% endblock %}{% block web_content %}{% endblock %}'}),
            'django.template.loaders.filesystem.Loader'],dirs=[str(Path(__file__).parents[1]/'questlog_web/templates')])
        from .release import records,record
        rows=records('classes')
        self.assertEqual(len(rows),15)
        for row in rows:
            with self.subTest(class_id=row['id']),patch.object(catalog,'render',return_value=HttpResponse()) as render:
                response=catalog.detail(self.request(),'classes',row)
                item=render.call_args.args[2]['item']
                self.assertEqual(response['Cache-Control'],'private, no-store')
                self.assertEqual(len(item['class_overview']['attributes']),8)
                self.assertNotIn('vins_reference_fields',item)
                html=render_to_string('questlog_web/partials/vins_catalog_evidence.html',{'item':item,'entity_type':'classes'})
                for label in ('Starting attributes','Starting equipment','Vigor','Arcane','Right hand'):
                    self.assertIn(label,html)
                for internal in ('Vins source facts','Stable Id','Route Id','Catalog Entity Type','Regulation Verified','Source Rows','Fmg Sha256','<pre'):
                    self.assertNotIn(internal,html)
                for group in item['class_overview']['equipment_groups']:
                    for equipment in group['items']:
                        self.assertIn(equipment['url'],html)
                        self.assertIsNotNone(record(equipment['stable_id']))
                self.assertIn('sm:grid-cols-4',html)
                self.assertIn('grid-cols-2',html)
                document=engine.get_template('questlog_web/er_err_catalog_detail.html').render(Context(render.call_args.args[2]))
                self.assertIn(row['name'],document)
                self.assertIn('Starting equipment',document)
                self.assertNotIn('No map location is available',document)
                self.assertNotIn('Stable Id',document)

    def test_class_overview_escapes_labels_and_keeps_unavailable_stats_explicit(self):
        source={**CLASS,'vigor':None,'starting_equipment':[
            {'slot':'rh1','name':'<script>alert(1)</script>','detail_url':'https://example.invalid/','upgrade_level':0}],
            'starting_spells':[123]}
        with patch.object(catalog,'records',return_value=[]):
            overview=catalog.class_overview(source)
        html=render_to_string('questlog_web/partials/vins_catalog_evidence.html',{
            'item':{**source,'class_overview':overview},'entity_type':'classes'})
        self.assertIn('&lt;script&gt;',html)
        self.assertNotIn('<script>',html)
        self.assertNotIn('https://example.invalid/',html)
        self.assertIn('Unavailable',html)
        self.assertIn('Starting spell unavailable',html)
        self.assertIsNone(overview['equipment_groups'][0]['items'][0]['url'])

    def test_generic_template_no_longer_renders_raw_encounter_records(self):
        html=render_to_string('questlog_web/partials/vins_catalog_evidence.html',{
            'item':{'base_combat_phases':[PHASE],'vins_encounter_evidence':catalog.evidence_rows(EVIDENCE)},'entity_type':'bosses'})
        self.assertNotIn('Vins phase profiles',html)
        self.assertNotIn('Encounter evidence and coverage',html)
        self.assertNotIn('fixture-source-hash',html)

    def test_builder_uses_new_asset_and_no_er_runtime(self):
        source=get_template('questlog_web/partials/vins_shared_builder_runtime.html').template.source
        self.assertIn('vins_shared_builder.20261107-2.js',source)
        script=(Path(__file__).resolve().parents[1]/'questlog_web/static/questlog_web/vins_shared_builder.20261107-2.js').read_text()
        self.assertIn('window.confirm(',script)
        self.assertIn('Existing equipment was kept.',script)
        self.assertIn('Spell damage and active spell effects are not simulated.',script)
        self.assertNotIn('/api/soulslike/classes/?game=elden_ring',script)

    def test_shared_templates_compile_and_preserve_vins_urls(self):
        for name in ('soulslike_database.html','er_err_catalog_detail.html','vins_builder.html'):
            get_template('questlog_web/'+name)
        source=get_template('questlog_web/soulslike_database.html').template.source
        self.assertIn("if (game === 'erv') return item.detail_url;",source)
        self.assertIn("game==='erv'?item.detail_url:erSystemDetailUrl('classes'",source)
        self.assertIn("game==='erv'?item.detail_url:erSystemDetailUrl('spirits'",source)

    def test_analysis_rejects_owner_overrides(self):
        self.assertEqual(planner.build_analysis(self.request({'owner_user_id':'1'})).status_code,400)

    def test_explicit_nested_reference_links_never_invent_er_fallbacks(self):
        source={**CLASS,'starting_equipment':[
            {'slot':'rh1','name':'Source weapon','detail_url':catalog.ROOT_URL+'weapons/abc/'},
            {'slot':'lh1','name':'Unresolved','detail_url':None},
            {'slot':'rh2','name':'Foreign game','detail_url':'/soulslike/database/elden-ring/weapons/abc/'}]}
        links=catalog.reference_links(source)
        self.assertEqual(links,[{'url':catalog.ROOT_URL+'weapons/abc/','name':'Source weapon','slot':'rh1'}])

    def test_incomplete_class_attributes_do_not_invent_a_level_or_crash(self):
        source={**CLASS,'vigor':None}
        with patch.object(planner,'records',side_effect=lambda category:[source] if category=='classes' else []):
            context=planner.build_context(self.request({'class':source['stable_id']}))
        self.assertIsNone(context['level'])
        self.assertTrue(context['errors'])

    @patch('app.elden_ring_vins.localization.class_text', return_value=None)
    def test_real_class_release_projects_all_15_source_labels(self, _text):
        from .knowledge import class_rows
        class_rows.cache_clear()
        self.addCleanup(class_rows.cache_clear)
        rows=class_rows()
        self.assertEqual(len(rows),15)
        self.assertTrue(all(row['name_status']=='localized_name_unavailable' for row in rows))
        self.assertTrue(all(row['name'].startswith('Class ') for row in rows))
        row=rows[0]
        context=planner.build_context(self.request({'class':row['stable_id']}))
        self.assertEqual(context['level'],row['level'])
        self.assertEqual(context['selected_equipment'],[])
        self.assertEqual(context['errors'],[])

    def test_real_affinity_is_forwarded_and_status_comes_from_calculator(self):
        from .calculator import weapon_variants, analyze_weapon
        identity,variants=next((key,variants) for key,variants in weapon_variants().items() if len(variants)>1)
        affinity=next(name for name in variants if name!='Standard')
        result=json.loads(planner.build_analysis(self.request({'rh1':'erv:weapon:'+str(identity),'rh1_affinity':affinity})).content)
        self.assertEqual(result['errors'],[])
        expected=analyze_weapon(identity,0,{key:10 for key in planner.STATS},affinity=affinity)
        actual=result['analyses'][0]
        self.assertEqual(actual['variant_weapon_id'],expected['variant_weapon_id'])
        self.assertEqual(actual['affinity'],affinity)
        self.assertEqual(actual['status_buildup'],expected['status_buildup'])
        self.assertEqual(actual['total_sheet_ar'],expected['total_sheet_ar'])

    def test_real_weapon_catalog_exposes_actual_affinities_and_native_effects(self):
        rows=catalog.catalog_rows('weapons')
        self.assertEqual(len(rows),478)
        self.assertTrue(any(len(row['available_affinities'])>1 for row in rows))
        statuses=[row for row in rows if row['native_statuses']]
        self.assertTrue(statuses)
        for row in statuses:
            self.assertEqual(row['native_statuses'],row['reference_calculation']['base_status_buildup'])
            self.assertTrue(row['native_status_verified'])

    def test_boss_list_and_page_are_compact_while_api_retains_full_contracts(self):
        boss=display_row('bosses','boss:1')
        evidence={**EVIDENCE,'contracts':[{'encounter_id':'source-encounter','healthbars':[{'entity_id':123}]}],
                  'unresolved':[{'reason':'missing_source','ordinal':3}]}
        with patch.object(catalog,'records',return_value=[boss]),patch.object(catalog,'record',return_value=boss),patch('app.elden_ring_vins.boss_contracts.encounter_evidence',return_value=evidence),patch('app.elden_ring_vins.boss_detail.encounter_evidence',return_value=evidence):
            row=catalog.catalog_rows('bosses')[0]
            self.assertNotIn('contracts',row['encounter_evidence'])
            self.assertEqual(row['encounter_evidence']['contract_ids'],['source-encounter'])
            self.assertEqual(row['encounter_evidence']['unresolved'],evidence['unresolved'])
            with patch.object(catalog,'render',return_value=HttpResponse()) as render:
                catalog.detail(self.request(),'bosses',boss)
        context=render.call_args.args[2]
        self.assertEqual(render.call_args.args[1],'questlog_web/soulslike_boss_detail.html')
        self.assertTrue(context['vins_unresolved'])
        self.assertNotIn('vins_encounter_evidence',context)
        from .knowledge import enrich_record
        with patch('app.elden_ring_vins.encounters.encounter_evidence',return_value=evidence):
            api=enrich_record(boss)
        self.assertEqual(api['encounter_evidence']['contracts'],evidence['contracts'])
