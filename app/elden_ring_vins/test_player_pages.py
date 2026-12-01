"""Player catalogs must not publish NPC implementation rows or JSON dumps."""
import json
from pathlib import Path
from unittest.mock import patch
from django.http import HttpResponse
from django.template import Engine,Context
from django.template.loader import render_to_string
from django.test import RequestFactory,SimpleTestCase,override_settings
from . import catalog
from .knowledge import magic_rows,spirit_rows,tear_rows,enrich_record
from .presentation import ash_profile,affinity_profile,tear_effects
from .release import records,record,stored_records,stored_record
from .skill_data import skills
from .supplements import bank_rows


@override_settings(CACHES={'default':{'BACKEND':'django.core.cache.backends.locmem.LocMemCache'}})
class PlayerPageTests(SimpleTestCase):
    def setUp(self):
        catalog.catalog_rows.cache_clear()
        self.addCleanup(catalog.catalog_rows.cache_clear)
        self.factory=RequestFactory()
        self.engine=Engine(loaders=[('django.template.loaders.locmem.Loader',{
            'questlog_web/base_web.html':'{% block extra_css %}{% endblock %}{% block web_content %}{% endblock %}'}),
            'django.template.loaders.filesystem.Loader'],dirs=[str(Path(__file__).parents[1]/'questlog_web/templates')])

    def page(self,category,row):
        request=self.factory.get('/');request.web_user=None
        with patch.object(catalog,'render',return_value=HttpResponse()) as render:
            response=catalog.detail(request,category,row)
        self.assertEqual(response['Cache-Control'],'private, no-store')
        context=render.call_args.args[2]
        return context,self.engine.get_template('questlog_web/er_err_catalog_detail.html').render(Context(context))

    def test_player_magic_excludes_npc_and_blank_rows_without_destroying_raw_bank(self):
        raw=list(bank_rows('Magic'));self.assertEqual(len(raw),320)
        npc={r['id'] for r in raw if '[NPC:' in (r.get('name') or '')}
        self.assertEqual(len(npc),100)
        rows=magic_rows();self.assertEqual(len(rows),219)
        self.assertFalse(npc & {r['id'] for r in rows})
        self.assertEqual({r['spell_type'] for r in rows},{'Sorcery','Incantation'})
        request=self.factory.get('/');request.web_user=None
        response=catalog.catalog_api(request,'spells')
        published=json.loads(response.content)['spells']
        self.assertEqual(len(published),219)
        self.assertTrue(all('[NPC:' not in r['name'] for r in published))
        self.assertIsNone(record('erv:spell:2050010'))

    def test_all_player_magic_pages_have_named_sections_not_raw_data(self):
        for row in magic_rows():
            with self.subTest(spell=row['name']):
                context,html=self.page('spells',row)
                for required in ('Spell details','Attribute requirements','Memory slots','How to obtain it'):
                    self.assertIn(required,html)
                for internal in ('Vins source facts','Stable Id','Route Id','Reference Targets','Regulation Verified','<pre','No map location is available'):
                    self.assertNotIn(internal,html)
                self.assertNotIn('vins_reference_fields',context['item'])
                self.assertEqual(context['item']['fp_cost'],row['fp_cost'])

    def test_skill_table_and_alabaster_effect_costs_and_compatibility_are_real(self):
        self.assertEqual(len(skills()),302)
        source=next(stored_record(r['stable_id']) for r in stored_records('ashes') if 'Alabaster' in r['name'])
        profile=ash_profile(source)
        self.assertEqual(profile['skill_id'],1040)
        self.assertEqual(profile['fp_cost'],15)
        self.assertIn('gravity well',profile['description'])
        self.assertIn('Greatswords',profile['compatibility'])
        self.assertIsNone(profile['stamina_cost'])
        self.assertFalse(profile['damage_calculated'])
        row=next(r for r in catalog.catalog_rows('ashes') if r['stable_id']==source['stable_id'])
        _,html=self.page('ashes',row)
        self.assertIn('What this skill does',html)
        self.assertIn('gravity well',html)
        self.assertIn('15 FP',html)
        self.assertIn('Compatible weapon types',html)
        self.assertNotIn('No map location is available',html)
        self.assertEqual(enrich_record(source)['skill_details']['fp_cost'],15)

    def test_all_ashes_have_descriptions_and_noninvented_skill_costs(self):
        rows=catalog.catalog_rows('ashes');self.assertEqual(len(rows),185)
        for row in rows:
            with self.subTest(ash=row['name']):
                source=stored_record(row['stable_id']);profile=row['skill_details']
                self.assertEqual(profile['description'],source.get('caption') or source.get('description') or '')
                identity=source['param']['swordArtsParamId']
                if profile['fp_cost'] is not None:
                    self.assertEqual(profile['fp_cost'],skills()[identity]['fields']['useMagicPoint_L2'])
                _,html=self.page('ashes',row)
                self.assertNotIn('Vins source facts',html)
                self.assertNotIn('<pre',html)

    def test_affinities_show_linked_weapon_names_and_actual_channels(self):
        rows=records('affinities');self.assertEqual(len(rows),14)
        for row in rows:
            with self.subTest(affinity=row['name']):
                profile=affinity_profile(row['name'])
                self.assertEqual(profile['weapon_count'],row['weapon_count'])
                self.assertTrue(profile['weapons'])
                _,html=self.page('affinities',row)
                self.assertIn('Compatible weapons and their damage profiles',html)
                self.assertIn(profile['weapons'][0]['url'],html)
                self.assertNotIn('Weapon Ids',html)
                self.assertNotIn('<pre',html)
        bloody=affinity_profile('Bloody')
        self.assertIn('Arcane',bloody['scaling_attributes'])
        self.assertNotIn('Holy',bloody['damage_channels'])

    def test_tears_and_spirits_show_text_costs_and_no_source_dump(self):
        for category,rows in (('tears',tear_rows()),('spirits',spirit_rows())):
            for row in rows:
                with self.subTest(category=category,item=row['name']):
                    _,html=self.page(category,row)
                    self.assertNotIn('Vins source facts',html)
                    self.assertNotIn('<pre',html)
                    self.assertIn('How to obtain it',html)
        tear=next(r for r in tear_rows() if r['id']==11000)
        effects=tear_effects(tear)
        self.assertEqual(effects['duration_seconds'],180)
        self.assertIn({'label':'Maximum HP','value':'+10.00%'},effects['effects'])
        spirit=next(r for r in spirit_rows() if r['id']==203000)
        self.assertEqual(spirit['fp_cost'],24)
        self.assertIsNone(spirit['hp_cost'])

    def test_schema_pins_reject_unapproved_skill_layout(self):
        from .param_decode import compile_schema
        with self.assertRaises(ValueError):compile_schema('SwordArtsParam',b'<PARAMDEF/>')

    def test_no_skill_is_not_a_fabricated_zero_cost_damage_attack(self):
        row=next(stored_record(r['stable_id']) for r in stored_records('ashes') if r['name']=='Ash of War: No Skill')
        profile=ash_profile(row)
        self.assertEqual(profile['fp_cost_status'],'no_configured_fp_input')
        self.assertIsNone(profile['fp_cost'])
        self.assertEqual(profile['fp_costs'],[])
