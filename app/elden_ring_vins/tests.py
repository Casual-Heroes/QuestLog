"""Vins supplements, fixture math and credential boundaries."""
import json
import math
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, RequestFactory
from app.lfg.lfg_api_auth import APIPrincipal
from app.corvus_gateway.auth import CORVUS_CALCULATE_SCOPE, CORVUS_READ_SCOPE
from .calculator import analyze_weapon, validate_fixtures, weapon_relationships, STATS
from .supplements import bank_row, supplement, read_document
from .api import weapon_analysis


class VinsWorkspaceTests(SimpleTestCase):
    def test_database_and_boss_list_use_the_exact_shared_template(self):
        from .catalog import database
        from django.http import HttpResponse
        for category in ('overview','bosses','weapons'):
            request=RequestFactory().get('/soulslike/database/elden-ring-vins/');request.web_user=None
            with patch('app.elden_ring_vins.catalog.render',return_value=HttpResponse()) as renderer:
                database(request,category)
            self.assertEqual(renderer.call_args.args[1],'questlog_web/soulslike_database.html')
            context=renderer.call_args.args[2]
            self.assertEqual(context['database_game'],'erv')
            self.assertEqual(context['database_category'],category)
            self.assertTrue(all(row['href'].startswith('/soulslike/database/elden-ring-vins/') for row in context['database_sections']))

    def test_shared_builder_components_do_not_load_er_runtime(self):
        from django.contrib.auth.models import AnonymousUser
        from .planner import builder
        request=RequestFactory().get('/soulslike/elden-ring-vins/builder/');request.session={};request.user=AnonymousUser()
        with patch('app.questlog_web.helpers.get_web_user',return_value=None):response=builder(request)
        for component in ('id="er-builder-shell"','id="weapon-combo-rh1"','id="equip-panel-armor"',
                          'id="class-grid"','id="ar-summary-list"','vins_shared_builder.20261107-2.js'):
            self.assertContains(response,component)
        self.assertNotContains(response,'const BUILD =')
        self.assertNotContains(response,'id="vins-build-form"')
        self.assertNotContains(response,'/soulslike/runs/?game=elden_ring')
        from pathlib import Path
        self.assertIn("extends 'questlog_web/soulslike_builder.html'",Path('app/questlog_web/templates/questlog_web/vins_builder.html').read_text())

    def test_vins_catalog_and_analysis_routes_do_not_accept_owner_overrides(self):
        from .catalog import catalog_rows
        from .planner import build_analysis
        from .release import records
        self.assertEqual(len(catalog_rows('weapons')),len(records('weapons')))
        self.assertTrue(all(row['stable_id'].startswith('erv:') for row in catalog_rows('bosses')))
        self.assertEqual(build_analysis(RequestFactory().get('/',{'owner_user_id':1})).status_code,400)

    def test_home_uses_err_layout_without_reference_page_clutter(self):
        from django.contrib.auth.models import AnonymousUser
        from .views import hub
        request=RequestFactory().get('/soulslike/elden-ring-vins/')
        request.session={};request.user=AnonymousUser()
        with patch('app.questlog_web.helpers.get_web_user',return_value=None):
            response=hub(request)
        self.assertContains(response,'sl-world-hero')
        self.assertContains(response,'Your Vins workspace')
        self.assertContains(response,'Open Build Planner')
        for obsolete in ('Available tools and calculation coverage','ISOLATED GAME DATA','vins-home-logo','Vins data. Vins builds.'):
            self.assertNotContains(response,obsolete)
        self.assertNotContains(response,'/static/questlog_web/vins.0366f4e9a9d9.webp')

    def test_canonical_builder_dispatch_cannot_fall_into_er(self):
        from django.http import HttpResponse
        from app.questlog_web.views_pages import soulslike_builder
        for alias in ('erv','vins','elden-ring-vins'):
            request=RequestFactory().get('/soulslike/builder/',{'game':alias});request.session={}
            with patch('app.questlog_web.helpers.get_web_user',return_value=None),patch('app.elden_ring_vins.planner.builder',return_value=HttpResponse()) as target:
                soulslike_builder(request)
            target.assert_called_once_with(request)

    def test_reforged_home_still_renders_its_original_tools(self):
        from django.contrib.auth.models import AnonymousUser
        from app.elden_ring_reforged.views import err_home
        request=RequestFactory().get('/soulslike/err/');request.session={};request.user=AnonymousUser()
        with patch('app.questlog_web.helpers.get_web_user',return_value=None),patch('app.questlog_web.views_pages._load_soulslike_stats',return_value={}):
            response=err_home(request)
        self.assertEqual(response.status_code,200)
        self.assertContains(response,'Start a Journey')
        self.assertContains(response,'Reforged')
        self.assertNotContains(response,'Vins draft')

    def test_home_inherits_the_actual_reforged_home_template(self):
        from django.template.loader import get_template
        template=get_template('questlog_web/vins_game_home.html')
        self.assertIn("extends 'elden_ring_reforged/home.html'",template.template.source)
        self.assertIn('.sl-world-vins',template.template.source)
        from pathlib import Path
        self.assertEqual(Path('app/questlog_web/templates/questlog_web/vins_reference.html').read_text().strip(),
                         "{% extends 'questlog_web/vins_database.html' %}")

    def test_boss_api_exposes_only_labeled_vins_base_phase_evidence(self):
        from app.corvus_gateway.views import _public_record
        from .release import records
        source=next(row for row in records('bosses') if row['stable_id']=='erv:boss:m10_00_00_00:10000216')
        result=_public_record('erv',source,include_vins_detail=True)
        self.assertTrue(result['data']['base_combat_phases'])
        self.assertEqual(result['data']['combat_profile_scope'],'base_npc_only_before_resident_and_event_effects')

    def test_planner_has_vins_scoped_weapons_armor_and_boss_phases(self):
        from . import planner
        from django.http import HttpResponse
        request=RequestFactory().get('/soulslike/elden-ring-vins/builder/',{
            'rh1':'erv:weapon:1000000','rh1_upgrade':'25','strength':'40','dexterity':'40',
            'boss':'erv:boss:m10_00_00_00:10000216'})
        request.session={}
        with patch('app.questlog_web.helpers.get_web_user',return_value=None),patch.object(planner,'render',return_value=HttpResponse()) as renderer:
            planner.builder(request)
        context=renderer.call_args.args[2]
        self.assertEqual(context['analyses'][0]['game'],'erv')
        self.assertTrue(all(slot['choices'] for slot in context['armor_selection_slots']))
        self.assertTrue(context['boss_phases'])
        self.assertEqual(context['errors'],[])
        self.assertTrue(all(row['game']=='erv' for row in context['weapon_choices']))

    def test_invalid_upgrade_text_does_not_crash_builder_seed(self):
        from . import planner
        from django.http import HttpResponse
        for value in ('²', '9' * 5000, '-1'):
            with self.subTest(upgrade=value[:20]):
                request=RequestFactory().get('/soulslike/elden-ring-vins/builder/',{'rh1_upgrade':value})
                request.session={}
                with patch('app.questlog_web.helpers.get_web_user',return_value=None),patch.object(planner,'render',return_value=HttpResponse()) as renderer:
                    response=planner.builder(request)
                self.assertEqual(response.status_code,200)
                self.assertEqual(renderer.call_args.args[2]['vins_seed']['upgrades']['rh1'],0)

    def test_foreign_weapon_and_invalid_attributes_never_fall_back(self):
        from . import planner
        from django.http import HttpResponse
        request=RequestFactory().get('/soulslike/elden-ring-vins/builder/',{'rh1':'err:weapon:1000000','strength':'999'})
        request.session={}
        with patch('app.questlog_web.helpers.get_web_user',return_value=None),patch.object(planner,'render',return_value=HttpResponse()) as renderer:
            planner.builder(request)
        context=renderer.call_args.args[2]
        self.assertTrue(context['errors'])
        self.assertEqual(context['analyses'],[])


class VinsCalculatorTests(SimpleTestCase):
    def test_all_fixture_intermediates_match_supplied_evidence(self):
        self.assertEqual(validate_fixtures()['fixtures_passed'], 8)
        fixtures=read_document('calculator','expected_calculations')['fixtures']
        for fixture in fixtures:
            result=analyze_weapon(fixture['weapon_id'],fixture['upgrade_level'],fixture['stats'])
            for channel, expected in fixture['expected']['elements'].items():
                actual=result['elements'][channel]
                self.assertEqual(len(actual['scaling_terms']),len(expected['scaling_terms']))
                for left,right in zip(actual['scaling_terms'],expected['scaling_terms']):
                    for key in ('weapon_correct','reinforce_correct_rate','graph_id','graph_value','multiplier','scaled_attack'):
                        self.assertTrue(math.isclose(left[key],right[key],rel_tol=1e-10,abs_tol=1e-9),key)

    def test_canonical_weapon_coverage_and_invalid_inputs(self):
        from .release import records
        self.assertEqual(len(weapon_relationships()),len(records('weapons')))
        for identity in weapon_relationships():
            result=analyze_weapon(identity,0,{key:99 for key in STATS})
            self.assertTrue(result['stable_id'].startswith('erv:'))
            self.assertTrue(math.isfinite(result['total_sheet_ar']))
        for identity,upgrade,stats in ((True,0,{}),(1000000,26,{}),(1000000,-1,{}),
                                      (1000000,0,{'strength':True}),(1000000,0,{'strength':100}),
                                      (1000000,0,{'owner_user_id':1}),(-1,0,{})):
            with self.assertRaises(ValueError):analyze_weapon(identity,upgrade,stats)

    def test_bank_access_is_fixed_and_read_only(self):
        self.assertEqual(bank_row('EquipParamWeapon',1000000)['id'],1000000)
        for bank,identity in (('../private',1000000),('web_users',1),('Magic','1 OR 1=1')):
            with self.assertRaises(ValueError):bank_row(bank,identity)
        _,metadata=supplement('calculator')
        self.assertEqual(metadata['banks']['Magic']['count'],320)
        self.assertEqual(metadata['banks']['SpEffectParam']['count'],14489)

    def test_asset_contract_does_not_authorize_persistence_or_auto_detection(self):
        doc=read_document('asset_contract','desktop_persistence_contract')
        self.assertFalse(doc['automatic_steam_detection'])
        self.assertFalse(doc['persistence']['er_err_state_import'])
        self.assertFalse(doc['security']['new_write_scope'])
        self.assertEqual(doc['persistence']['namespace'],'erv')

    @patch('app.corvus_gateway.auth.resolve_api_principal')
    def test_api_requires_calculation_authority_and_does_not_save(self,resolve):
        principal=APIPrincipal(key='test',actor=SimpleNamespace(id=77,is_admin=True),scopes=frozenset({CORVUS_CALCULATE_SCOPE}),client_key='test',is_token=True)
        resolve.return_value=principal
        factory=RequestFactory()
        response=weapon_analysis(factory.post('/api/v1/corvus/erv/weapon-analysis/',data=json.dumps({'weapon_id':1000000,'upgrade_level':25,'stats':{'strength':40,'dexterity':40}}),content_type='application/json'))
        self.assertEqual(response.status_code,200)
        self.assertEqual(response['Cache-Control'],'no-store')
        self.assertEqual(json.loads(response.content)['game'],'erv')
        resolve.return_value=APIPrincipal(key='test',actor=SimpleNamespace(id=77),scopes=frozenset({CORVUS_READ_SCOPE}),client_key='test',is_token=True)
        response=weapon_analysis(factory.post('/api/v1/corvus/erv/weapon-analysis/',data='{}',content_type='application/json'))
        self.assertEqual(response.status_code,403)

    @patch('app.corvus_gateway.auth.resolve_api_principal')
    def test_api_rejects_scope_expansion_and_unsafe_inputs(self,resolve):
        resolve.return_value=APIPrincipal(key='test',actor=SimpleNamespace(id=77,is_admin=True),scopes=frozenset({CORVUS_CALCULATE_SCOPE}),client_key='test',is_token=True)
        factory=RequestFactory()
        for payload in ({'weapon_id':'err:weapon:1000000'},
                        {'weapon_id':1000000,'stats':{'strength':float('nan')}},
                        {'weapon_id':1000000,'game':'err'},
                        {'weapon_id':1000000,'owner_user_id':1},
                        {'weapon_id':1000000,'upgrade_level':26}):
            response=weapon_analysis(factory.post('/api/v1/corvus/erv/weapon-analysis/',data=json.dumps(payload),content_type='application/json'))
            self.assertIn(response.status_code,(400,403))
        with patch('app.elden_ring_vins.api.validate_fixtures',side_effect=ValueError):
            response=weapon_analysis(factory.post('/api/v1/corvus/erv/weapon-analysis/',data=json.dumps({'weapon_id':1000000}),content_type='application/json'))
        self.assertEqual(response.status_code,503)
