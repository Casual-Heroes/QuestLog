"""Real Vins bosses use ER/ERR's shared page without raw dumps or foreign calls."""
from pathlib import Path
from unittest.mock import patch
from django.http import HttpResponse
from django.template import Engine,Context
from django.test import SimpleTestCase,RequestFactory,override_settings
from . import catalog
from .boss_detail import context,damage_presentation
from .release import records,record
from .encounters import encounter_evidence


@override_settings(CACHES={'default':{'BACKEND':'django.core.cache.backends.locmem.LocMemCache'}})
class BossDetailTests(SimpleTestCase):
    def setUp(self):
        self.rows=records('bosses');self.factory=RequestFactory()
        self.engine=Engine(loaders=[('django.template.loaders.locmem.Loader',{
            'questlog_web/base_web.html':'{% block extra_css %}{% endblock %}{% block web_content %}{% endblock %}'}),
            'django.template.loaders.filesystem.Loader'],dirs=[str(Path(__file__).parents[1]/'questlog_web/templates')])

    def request(self,values=None,user=None):
        r=self.factory.get('/',values or {});r.web_user=user;return r

    def test_abductors_use_shared_boss_page_and_are_not_consecutive_phases(self):
        row=next(r for r in self.rows if r['name']=='Abductor Virgin (Swinging Sickle)')
        with patch.object(catalog,'render',return_value=HttpResponse()) as renderer:
            response=catalog.detail(self.request(),'bosses',row)
        self.assertEqual(renderer.call_args.args[1],'questlog_web/soulslike_boss_detail.html')
        c=renderer.call_args.args[2]
        self.assertTrue(c['vins_components'])
        self.assertEqual(c['boss']['hp'],4254)
        self.assertEqual(c['vins_stance'],162.5)
        self.assertEqual(c['best_damage_label'],'Lightning')
        self.assertEqual(c['best_damage_multiplier_label'],'1.20×')
        html=self.engine.get_template('questlog_web/soulslike_boss_detail.html').render(Context(c))
        for text in ('Enemies in this fight','Status resistance','Where damage gets through','162.5','4254','Show stats'):
            self.assertIn(text,html)
        for text in ('Phase 1','Phase 2','NPC param','supplied_phase_contract','Decoded Npc Rows','Base Archive Sha256','<pre','No map location is available'):
            self.assertNotIn(text,html)
        self.assertEqual(response['Cache-Control'],'private, no-store')
        listed=next(r for r in catalog.catalog_rows('bosses') if r['stable_id']==row['stable_id'])
        self.assertTrue(all(not p['label'].startswith('Phase ') for p in listed['combat']['phase_profiles']))

    def test_every_published_boss_renders_without_raw_records_or_er_requests(self):
        self.assertEqual(len(self.rows),257)
        template=self.engine.get_template('questlog_web/soulslike_boss_detail.html')
        for row in self.rows:
            with self.subTest(boss=row['stable_id']):
                c=context(self.request(user={'id':1}),record(row['stable_id']),row)
                html=template.render(Context(c))
                self.assertIn('Boss combat summary',html)
                self.assertIn('Where damage gets through',html)
                self.assertIn('Open Vins planner',html)
                self.assertFalse(c['combat_profile_complete'])
                self.assertEqual(c['database_build_token'],'')
                for forbidden in ('Vins phase profiles','supplied_phase_contract','npc_before_area','Encounter evidence and coverage',
                                  'NPC param','<pre','/api/soulslike/builds/','/api/soulslike/boss-matchup/',
                                  'id="boss-saved-build-select"','id="boss-matchup-form"','Loading saved builds'):
                    self.assertFalse(forbidden in html,msg='Unexpected boss-page content: '+forbidden)

    def test_component_selection_uses_exact_chosen_profile(self):
        row=next(r for r in self.rows if r['name']=='Abductor Virgin (Swinging Sickle)')
        source=record(row['stable_id']);profiles=encounter_evidence(row['stable_id'])['phases']
        for i,p in enumerate(profiles,1):
            c=context(self.request({'part':str(i)}),source,row)
            self.assertEqual(c['vins_selected_profile'],p['name'])
            self.assertEqual(c['boss']['hp'],p['hp'])
            self.assertEqual(c['vins_stance'],p['stance'])
            self.assertEqual(sum(v['selected'] for v in c['vins_profiles']),1)

    def test_each_separate_boss_defaults_to_its_own_primary_actor(self):
        row=next(r for r in self.rows if r['name']=='Abductor Virgin (Wheel)')
        c=context(self.request(),record(row['stable_id']),row)
        self.assertEqual(c['vins_selected_profile'],'Abductor Virgin (Wheel)')

    def test_resistance_999_is_not_relabelled_as_verified_immunity(self):
        row=next(r for r in self.rows if r['name']=='Abductor Virgin (Swinging Sickle)')
        c=context(self.request(),record(row['stable_id']),row)
        self.assertTrue(all(r['threshold']==999 and not r['immune'] for r in c['status_rows']))
        html=self.engine.get_template('questlog_web/soulslike_boss_detail.html').render(Context(c))
        self.assertIn('Base: 999 buildup',html)
        self.assertNotIn('1st proc:',html)
        self.assertNotIn('>Immune<',html)

    def test_invalid_component_and_foreign_build_never_expand_scope(self):
        row=self.rows[0]
        for value in ('0','999','²','-1','err:boss:1'):
            self.assertEqual(catalog.detail(self.request({'part':value}),'bosses',row).status_code,400)
        c=context(self.request({'build':'foreign','game':'err'}),record(row['stable_id']),row)
        self.assertEqual(c['database_game'],'erv')
        self.assertEqual(c['database_build_token'],'')
        self.assertNotIn('foreign',c['vins_planner_url'])
        self.assertFalse(c['warden_user_agents_available'])

    def test_empty_negation_does_not_invent_a_weakness(self):
        data=damage_presentation([])
        self.assertEqual(data['damage_rows'],[])
        self.assertEqual(data['best_damage_label'],'')
