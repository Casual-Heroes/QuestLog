"""Casting and target-free status regression tests, no production saves."""
from pathlib import Path
import json
import subprocess
from unittest.mock import patch

from django.test import SimpleTestCase, RequestFactory

from app.questlog_web.soulslike_database_release import (
    _err_builder_regulation, _vanilla_builder_regulation, _regulation_weapon_ar,
    api_sl_weapon_rankings,
)
from app.questlog_web.weapon_status_application import weapon_status_application
from app.corvus_gateway.comparisons import compare_weapons
from app.corvus_gateway.err_deep import err_regulation_domain


class WeaponCombatProfileTests(SimpleTestCase):
    def test_weapon_layout_is_wider_but_overflow_stays_inside_accessible_table(self):
        from django.template.loader import get_template
        source=get_template('questlog_web/soulslike_database.html').template.source
        scope='.gdb-shell:is([data-game="elden_ring"],[data-game="err"])[data-category="weapons"]'
        self.assertIn(scope+' .gdb-content-width { width:100%; max-width:100rem; min-width:0; }',source)
        self.assertIn(scope+' .gdb-desktop-table { width:100%; max-width:100%; overflow-x:auto;',source)
        self.assertIn('min-width:92rem; table-layout:auto;',source)
        self.assertIn('gdb-content-width mx-auto max-w-7xl px-4 py-8',source)
        self.assertIn('tabindex="0" role="region"',source)
        self.assertIn('scroll horizontally for additional columns',source)
        self.assertIn('.gdb-desktop-table{display:none}',source)

    def test_real_staff_comparison_distinguishes_casting_from_melee_ar_for_both_games(self):
        stats={k:40 for k in ('vigor','mind','endurance','strength','dexterity','intelligence','faith','arcane')}
        for game,loader in (('err',_err_builder_regulation),('elden_ring',_vanilla_builder_regulation)):
            analysis={'game_key':game,'build':{'source':'reference_stats'},'calculated':{'effective_stats':stats}}
            result=compare_weapons(analysis,[{'name':'Academy Glintstone Staff'},{'name':"Astrologer's Staff"}],['sorcery_scaling'])
            self.assertEqual(result['release']['game_key'],game)
            self.assertEqual(result['stats'],stats)
            self.assertIsNone(result['overall_winner'])
            regulation=loader()
            for row in result['weapons']:
                expected=_regulation_weapon_ar(regulation,regulation['weapons'][row['name']]['Standard'],stats,game)
                self.assertEqual(row['sorcery_scaling'],expected['sorcery_scaling'])
                self.assertGreater(row['sorcery_scaling'],100)
                self.assertIsNone(row['incantation_scaling'])
                self.assertTrue(row['casting_attribute_contributions'])
                self.assertNotEqual(row['ar'],row['sorcery_scaling'])

    def test_status_application_has_explicit_modifiers_including_zero_and_no_target(self):
        release={'stance_source_release':'fixture','weapons':{'Example':{'Blood':{'behavior_variation_id':7}}},
                 'move_sets':{'7':{'normal':[
                     {'label':'Contact','source_id':1,'weapon_status_multiplier':0.65},
                     {'label':'Zero','source_id':2,'weapon_status_multiplier':0},
                     {'label':'Unknown','source_id':3}]}}}
        with patch('app.questlog_web.weapon_status_application._release',return_value=release), patch(
            'app.questlog_web.weapon_status_application._attack_status_rates',return_value=('fixture',{1:.65,2:0})):
            profile=weapon_status_application('err','Example','Blood',{'bleed':100,'madness':80})
            self.assertEqual(len(profile['attacks']),2)
            self.assertEqual(profile['attacks'][0]['buildup_per_contact'],{'bleed':65,'madness':52})
            self.assertEqual(profile['attacks'][1]['buildup_per_contact'],{'bleed':0,'madness':0})
            self.assertNotIn('hits_to_proc',json.dumps(profile))
            self.assertEqual(weapon_status_application('err','Example','Frenzied',{'madness':100})['status'],'insufficient_data')
            self.assertEqual(weapon_status_application('err','Example','Blood',{})['status'],'not_applicable')

    def test_real_status_attack_rows_and_attribute_damage_reconcile(self):
        stats={k:40 for k in ('vigor','mind','endurance','strength','dexterity','intelligence','faith','arcane')}
        for game,loader,affinity in (('err',_err_builder_regulation,'Frenzied'),('elden_ring',_vanilla_builder_regulation,'Blood')):
            regulation=loader();variant=regulation['weapons']['Dagger'][affinity]
            result=_regulation_weapon_ar(regulation,variant,stats,game)
            profile=weapon_status_application(game,'Dagger',affinity,result['status_buildup'])
            self.assertEqual(profile['status'],'available')
            self.assertTrue(profile['attacks'])
            for move in profile['attacks']:
                self.assertIsInstance(move['attack_param_id'],int)
                for key,value in move['buildup_per_contact'].items():
                    self.assertAlmostEqual(value,result['status_buildup'][key]*move['weapon_status_multiplier'],places=5)
            for key,channel in result['attribute_damage_contributions'].items():
                self.assertAlmostEqual(channel['upgraded_base']+sum(channel['attributes'].values()),result['raw_breakdown'][key],places=4)

    def test_raw_err_weapon_lookup_supplies_reference_profile_and_comparison_path(self):
        result=err_regulation_domain('weapons',query='Academy Glintstone Staff',limit=1)
        row=result['results'][0]
        self.assertEqual(row['reference_profile']['stats']['intelligence'],10)
        self.assertIsNotNone(row['reference_profile']['sorcery_scaling'])
        self.assertEqual(row['comparison_endpoint'],'/api/v1/corvus/weapon-compare/')

    def test_normal_gateway_records_and_detail_pages_expose_casting(self):
        from app.corvus_gateway.views import _public_record
        from app.questlog_web.views_er_err_catalog import catalog_rows
        from app.questlog_web.soulslike_database_release import soulslike_weapon_detail
        import inspect
        for game in ('err','elden_ring'):
            source=next(r for r in catalog_rows(game,'weapons') if r['name']=='Academy Glintstone Staff')
            record=_public_record(game,{**source,'type':'weapons','catalog_entity_type':'weapons'})
            self.assertIsNotNone(record['reference_profile']['sorcery_scaling'])
            self.assertEqual(record['reference_profile']['stats']['intelligence'],10)
            self.assertEqual(record['agent_actions']['weapon_compare']['game'],game)
            request=RequestFactory().get('/',{'game':game,'intelligence':60});request.web_user=None
            with patch('app.questlog_web.soulslike_database_release.render') as render:
                inspect.unwrap(soulslike_weapon_detail)(request,'Academy Glintstone Staff')
            row=render.call_args.args[2]['affinity_rows'][0]
            self.assertGreater(row['sorcery_scaling'],100)
            self.assertIn('status_application',row)

    def test_incantation_scaling_and_equipped_status_profile_use_correct_component(self):
        from app.corvus_gateway.build_analysis import _weapon_results
        stats={k:80 for k in ('vigor','mind','endurance','strength','dexterity','intelligence','faith','arcane')}
        for game,loader in (('err',_err_builder_regulation),('elden_ring',_vanilla_builder_regulation)):
            regulation=loader()
            name=next(name for name,variants in regulation['weapons'].items() if (variants.get('Standard') or {}).get('incantation_tool'))
            result=compare_weapons({'game_key':game,'build':{},'calculated':{'effective_stats':stats}},
                [{'name':name}],['incantation_scaling'])
            self.assertGreater(result['weapons'][0]['incantation_scaling'],100)
        regulation=_err_builder_regulation()
        results,_,_=_weapon_results('err',regulation,{'weapon_upgrade_levels':{'rh1':25}},
            {'weapons':{'rh1':{'name':'Dagger','affinity':'Frenzied'}}},stats,
            {'per_slot':{'rh1':{'status_additions':{'madness':10},'status_multipliers':{'madness':1.5}}}})
        row=results['rh1']
        self.assertEqual(row['status_application']['sheet_buildup'],row['status_buildup'])
        for attack in row['status_application']['attacks']:
            self.assertAlmostEqual(attack['buildup_per_contact']['madness'],
                                   row['status_buildup']['madness']*attack['weapon_status_multiplier'])

    def test_site_weapon_rankings_include_same_calculations(self):
        request=RequestFactory().get('/',{'game':'err','intelligence':40,'arcane':40,'affinity':'Standard'})
        response=api_sl_weapon_rankings(request)
        self.assertEqual(response.status_code,200)
        rows=json.loads(response.content)['rankings']
        staff=next(r for r in rows if r['name']=='Academy Glintstone Staff')
        self.assertGreater(staff['sorcery_scaling'],100)
        self.assertIn('status_application',staff)
        self.assertIn('casting_attribute_contributions',staff)

    def test_browser_helpers_render_casting_and_contact_values_and_escape_labels(self):
        source=Path('app/questlog_web/templates/questlog_web/soulslike_database.html').read_text()
        helpers=source.split('  function weaponCastingProfile(row)',1)[1].split('  function affinityCalculation(item)',1)[0]
        script="""const number=String;const label=String;const attackLabels={'1':'Magic'};
        const escapeHtml=s=>String(s).replaceAll('<','&lt;').replaceAll('>','&gt;');
        """+'function weaponCastingProfile(row)'+helpers+"""
        const casting=weaponCastingProfile({sorcery_scaling:250,incantation_scaling:null});
        if(!casting.includes('Sorcery 250') || !casting.includes('not damage per cast'))throw Error(casting);
        const status=weaponStatusProfile({status_buildup:{bleed:100},status_application:{attacks:[
            {label:'<unsafe>',weapon_status_multiplier:.65,buildup_per_contact:{bleed:65}}]}});
        if(!status.includes('bleed 65') || !status.includes('65%') || status.includes('<unsafe>'))throw Error(status);
        const playerFacing=status.split('<details')[0];
        if(!playerFacing.includes('Buildup per hit') || !playerFacing.includes('bleed 65'))throw Error(playerFacing);
        if(playerFacing.includes('65%') || playerFacing.includes('Attack ID') || playerFacing.includes('Decoded attack rows'))throw Error(playerFacing);
        if(!status.includes('Calculation details') || !status.includes('Combo and dual-wield totals'))throw Error(status);
        console.log('browser helper checks passed');"""
        result=subprocess.run(['node','-e',script],capture_output=True,text=True,check=False)
        self.assertEqual(result.returncode,0,result.stderr)

    def test_weapon_detail_uses_player_facing_attack_table_and_separate_math(self):
        from django.template.loader import get_template
        html=get_template('questlog_web/soulslike_weapon_detail.html').render({
            'affinity_rows':[{'affinity':'Soporific','upgrade_level':18,
                'status_buildup':[{'label':'Sleep','value':84}],
                'status_application':{'source_release':'2.3.8.1','move_mapping_source_release':'2.3.8.1','attacks':[
                    {'label':'Light attack','attack_param_id':123,'weapon_status_multiplier':.85,
                     'buildup_per_contact':{'sleep':71.4}}]}}]})
        start=html.index('Casting and status buildup')
        profile=html[start:html.index('Calculation details',start)]
        self.assertIn('Buildup per hit',profile)
        self.assertIn('Sleep 71.40',profile)
        self.assertNotIn('Attack ID',profile)
        self.assertNotIn('Representative decoded attack rows',profile)
        self.assertIn('Attack ID 123',html)

    def test_rendered_er_err_scripts_parse_and_weapon_detail_template_compiles(self):
        from html.parser import HTMLParser
        from django.template.loader import get_template
        class Scripts(HTMLParser):
            def __init__(self):super().__init__();self.active=False;self.scripts=[]
            def handle_starttag(self,tag,attrs):
                if tag=='script':
                    attrs=dict(attrs);self.active=not attrs.get('src') and attrs.get('type','') not in ('application/json','application/ld+json')
            def handle_endtag(self,tag):
                if tag=='script':self.active=False
            def handle_data(self,data):
                if self.active:self.scripts.append(data)
        get_template('questlog_web/soulslike_weapon_detail.html')
        for game in ('elden_ring','err'):
            html=get_template('questlog_web/soulslike_database.html').render({'game':game,'category':'weapons'})
            parser=Scripts();parser.feed(html)
            for script in parser.scripts:
                result=subprocess.run(['node','--check'],input=script,capture_output=True,text=True,check=False)
                self.assertEqual(result.returncode,0,result.stderr)
