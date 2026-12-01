"""Vins detail/list/native-calculator parity through the actual ER/ERR template."""
from pathlib import Path
from unittest.mock import patch
from django.http import HttpResponse
from django.template import Engine,Context
from django.test import SimpleTestCase,RequestFactory,override_settings
from . import catalog
from .calculator import analyze_weapon,weapon_variants
from .release import records,record,stored_record
from .weapon_detail import context


@override_settings(CACHES={'default':{'BACKEND':'django.core.cache.backends.locmem.LocMemCache'}})
class WeaponDetailTests(SimpleTestCase):
    def setUp(self):
        self.factory=RequestFactory()
        self.rows={r['name']:r for r in records('weapons')}
        self.engine=Engine(loaders=[('django.template.loaders.locmem.Loader',{
            'questlog_web/base_web.html':'{% block extra_css %}{% endblock %}{% block web_content %}{% endblock %}'}),
            'django.template.loaders.filesystem.Loader'],dirs=[str(Path(__file__).parents[1]/'questlog_web/templates')])

    def request(self,values=None):
        request=self.factory.get('/',values or {});request.web_user=None
        return request

    def test_staff_uses_same_full_detail_template_and_calculation_as_list(self):
        row=self.rows['Academy Glintstone Staff']
        with patch.object(catalog,'render',return_value=HttpResponse()) as renderer:
            response=catalog.detail(self.request(),'weapons',row)
        self.assertEqual(renderer.call_args.args[1],'questlog_web/soulslike_weapon_detail.html')
        data=renderer.call_args.args[2];standard=next(r for r in data['affinity_rows'] if r['affinity']=='Standard')
        expected=analyze_weapon(33200000,0,{})
        self.assertEqual(standard['ar'],expected['total_sheet_ar'])
        self.assertEqual(standard['sorcery_scaling'],expected['sorcery_scaling'])
        self.assertEqual(standard['incantation_scaling'],expected['incantation_scaling'])
        self.assertEqual(standard['ar'],27)
        self.assertEqual(standard['sorcery_scaling'],110)
        html=self.engine.get_template('questlog_web/soulslike_weapon_detail.html').render(Context(data))
        for text in ('Casting and status buildup','Sorcery 110','Incantation 110','Physical 27','Upgrade level','Compare your attributes','How to get this weapon'):
            self.assertIn(text,html)
        self.assertNotIn('weapon-to-journey',html)
        self.assertIn('/soulslike/elden-ring-vins/builder/?',html)
        self.assertEqual(response['Cache-Control'],'private, no-store')

    def test_zero_weight_and_requirements_remain_actual_vins_values(self):
        row=self.rows['Academy Glintstone Staff'];source=record(row['stable_id'])
        self.assertEqual(source['weight'],0)
        self.assertTrue(all(v==0 for v in source['requirements'].values()))
        data=context(self.request(),source,row)
        self.assertEqual(data['affinity_rows'][0]['weight'],0)
        self.assertEqual(data['affinity_rows'][0]['requirements'],{})

    def test_all_affinities_match_native_math_at_selected_stats_and_upgrade(self):
        row=self.rows['Longsword'];source=record(row['stable_id'])
        stats={'strength':40,'dexterity':25,'intelligence':35,'faith':30,'arcane':45}
        data=context(self.request({**stats,'upgrade':10}),source,row)
        self.assertEqual(data['calculator_stats'],stats)
        self.assertGreater(len(data['affinity_rows']),1)
        for displayed in data['affinity_rows']:
            result=analyze_weapon(int(source['id']),10,stats,displayed['affinity'])
            self.assertEqual(displayed['ar'],result['total_sheet_ar'])
            self.assertEqual(displayed['ar'],sum(displayed['ar_breakdown'].values()))
            self.assertEqual(displayed['sorcery_scaling'],result['sorcery_scaling'])
        self.assertIn('rh1_upgrade=10',data['weapon_builder_url'])
        self.assertIn('strength=40',data['weapon_builder_url'])

    def test_status_buildup_uses_weapon_value_without_guessing_attack_sequence(self):
        row=self.rows['Longsword'];source=record(row['stable_id'])
        data=context(self.request({'arcane':60}),source,row)
        status_rows=[r for r in data['affinity_rows'] if r['status_buildup']]
        self.assertTrue(status_rows)
        self.assertTrue(all(r['status_application']=={} for r in status_rows))
        html=self.engine.get_template('questlog_web/soulslike_weapon_detail.html').render(Context(data))
        self.assertIn('Weapon buildup',html)
        self.assertNotIn('Per 100-status contact',html)

    def test_invalid_inputs_do_not_silently_use_defaults_or_other_game(self):
        row=self.rows['Academy Glintstone Staff']
        for values in ({'intelligence':'²'},{'strength':100},{'upgrade':999},{'upgrade':-1},{'arcane':'x'}):
            with self.subTest(values=values):
                self.assertEqual(catalog.detail(self.request(values),'weapons',row).status_code,400)

    def test_builder_remains_vins_only_even_with_foreign_build_query(self):
        row=self.rows['Academy Glintstone Staff']
        data=context(self.request({'build':'foreign','game':'err','intelligence':40}),record(row['stable_id']),row)
        self.assertEqual(data['database_game'],'erv')
        self.assertEqual(data['database_build_token'],'')
        self.assertNotIn('foreign',data['weapon_builder_url'])
        self.assertNotIn('game=err',data['weapon_builder_url'])

    def test_listing_contains_numeric_scaling_from_same_calculation(self):
        row=next(r for r in catalog.catalog_rows('weapons') if r['name']=='Academy Glintstone Staff')
        self.assertEqual(row['scaling']['int'],'0.95×')
        script=Path('app/questlog_web/templates/questlog_web/soulslike_database.html').read_text()
        self.assertIn('value.upgraded_attribute_coefficients',script)
        self.assertIn("query.set('upgrade',ranked?.upgrade_level ?? 0)",script)

    def test_weapon_and_armor_lists_expose_same_acquisition_as_detail(self):
        from .acquisitions import acquisition_details
        for category in ('weapons','armor','talismans'):
            for row in catalog.catalog_rows(category):
                with self.subTest(category=category,name=row['name']):
                    expected=acquisition_details(record(row['stable_id']))
                    self.assertEqual(row['has_player_acquisition'],bool(expected['rows']))
                    self.assertEqual(bool(row['acquisition_sources']),bool(expected['rows']))
        staff=next(r for r in catalog.catalog_rows('weapons') if r['name']=='Academy Glintstone Staff')
        self.assertTrue(staff['has_player_acquisition'])
        self.assertIn('Glintstone Sorcerer',staff['location_summary'])
        request=self.request()
        import json
        payload=json.loads(catalog.catalog_api(request,'weapons').content)
        api_staff=next(r for r in payload['weapons'] if r['name']==staff['name'])
        self.assertEqual(api_staff['location_summary'],staff['location_summary'])
