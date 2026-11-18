"""Shared filter semantics, isolated references and public route regressions."""
import json
import subprocess
import hashlib
import tempfile
from zipfile import ZipFile
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase, RequestFactory
from django.template.loader import get_template
from django.urls import resolve, reverse

from app.questlog_web.weapon_filtering import native_status_profile, filter_weapon_rows
from app.questlog_web.soulslike_database_release import _err_builder_regulation, _vanilla_builder_regulation


class WeaponFilterTests(SimpleTestCase):
    def test_native_is_independent_of_added_affinities(self):
        for loader in (_err_builder_regulation, _vanilla_builder_regulation):
            data = loader()
            self.assertIn('bleed', native_status_profile(data, 'Uchigatana')['innate_statuses'])
            self.assertEqual(native_status_profile(data, 'Dagger')['innate_statuses'], [])
            self.assertFalse(native_status_profile(data, 'does not exist')['native_status_verified'])
        data = {'weapons': {'Example': {'Blood': {'status': {'base_by_level': [{'bleed': 100}]}},
                                       'Standard': {}}}}
        self.assertEqual(native_status_profile(data, 'Example')['innate_statuses'], [])

    def test_composable_filters_and_invalid_inputs(self):
        rows = [dict(name='Katana', max_upgrade=25, weight=3, requirements={'dex':15},
                     available_affinities=['Standard','Blood'], innate_statuses=['bleed'], native_status_verified=True),
                dict(name='Unknown', innate_statuses=[], native_status_verified=False)]
        params = dict(innate_status='bleed', usable_only='1', compatible_only='1', max_weight='4', upgrade_path='standard')
        self.assertEqual(filter_weapon_rows(rows, params, {'dexterity':15}, 'Blood'), rows[:1])
        self.assertEqual(filter_weapon_rows(rows, params, {'dexterity':14}, 'Blood'), [])
        self.assertEqual(filter_weapon_rows(rows, params, {'dexterity':15}, 'Sleep'), [])
        self.assertEqual(filter_weapon_rows(rows, {'innate_status':'none'}, {}), [])
        for params in ({'innate_status':'<script>'},{'max_weight':'nan'},{'max_weight':'-1'},{'upgrade_path':'fake'}):
            with self.assertRaises(ValueError): filter_weapon_rows(rows,params,{})

    def test_browser_matches_server_native_rules(self):
        script = Path('app/questlog_web/static/questlog_web/weapon_filters.20261104.js').read_text()
        code = 'global.window={};\n'+script+'''
const match=window.QuestLogWeaponFilters.matches;
const weapon={native_status_verified:true,innate_statuses:['bleed'],max_upgrade:25,weight:3,requirements:{dex:15},available_affinities:['Blood']};
const filters={innate_status:'bleed',upgrade_path:'standard',max_weight:'4',usable_only:true,compatible_only:true};
if(!match(weapon,filters,{stats:{dexterity:15},affinity:'Blood'}))throw Error('valid weapon rejected');
if(match(weapon,{...filters,innate_status:'sleep'},{stats:{dexterity:15},affinity:'Blood'}))throw Error('affinity changes innate status');
if(match(weapon,filters,{stats:{dexterity:14},affinity:'Blood'}))throw Error('requirements ignored');
if(match({...weapon,native_status_verified:false},filters,{stats:{dexterity:15},affinity:'Blood'}))throw Error('unknown treated as verified');
'''
        subprocess.run(['node','-e',code],check=True,capture_output=True)

    def test_browser_search_normalizes_typographic_punctuation(self):
        script = Path('app/questlog_web/static/questlog_web/weapon_filters.20261104.js').read_text()
        code = 'global.window={};\n' + script + '''
const normalize=window.QuestLogWeaponFilters.normalizeText;
if(!normalize("Celebrant's Cleaver").includes(normalize('Celebrant\u2019s Cleaver')))throw Error('curly apostrophe did not match');
if(!normalize('Reverse-Bladed Sword').includes(normalize('Reverse\u2011Bladed Sword')))throw Error('typographic hyphen did not match');
'''
        subprocess.run(['node','-e',code],check=True,capture_output=True)

    def test_err_catalog_exposes_celebrants_cleaver(self):
        from app.questlog_web.views_er_err_catalog import catalog_rows
        matches = [
            row for row in catalog_rows('err', 'weapons')
            if row['name'] == "Celebrant's Cleaver"
        ]
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]['regulation_id'], 14060000)
        self.assertTrue(matches[0]['has_player_acquisition'])
        self.assertEqual(matches[0]['location_coverage']['exact_location_count'], 22)

    def test_templates_compile_and_share_filter_component(self):
        for page in ('soulslike_database','soulslike_builder','soulslike_boss_detail'):
            template=get_template('questlog_web/'+page+'.html')
            self.assertIn('partials/weapon_filters.html',template.template.source)

    def test_filter_chips_clear_without_losing_game_or_build(self):
        script=Path('app/questlog_web/static/questlog_web/weapon_filters.20261104.js').read_text()
        setup='''
global.window={};
global.location={search:'?game=err&build=selected&innate_status=bleed',href:'https://questlog.casual-heroes.com/test/?game=err&build=selected&innate_status=bleed'};
let replaced='';global.history={replaceState:(state,title,url)=>{replaced=url;location.href='https://questlog.casual-heroes.com'+url}};
const keys=['innate_status','usable_only','compatible_only','upgrade_path','max_weight'];
const inputs=Object.fromEntries(keys.map(key=>[key,{dataset:{filter:key},value:'',checked:false,type:key.endsWith('_only')?'checkbox':'text',tagName:'INPUT'}]));
const counter={textContent:''};const chips={children:[],replaceChildren(){this.children=[]},append(el){this.children.push(el)}};
global.document={getElementById:()=>chips,createElement:()=>({addEventListener(name,cb){this[name]=cb}})};
const root={dataset:{chips:'chips'},querySelector(selector){return selector==='[data-filter-count]'?counter:inputs[selector.match(/"([^"]+)"/)[1]]},querySelectorAll:()=>Object.values(inputs),addEventListener(){}};
'''
        checks='''
let changes=0;const control=window.QuestLogWeaponFilters.bind(root,()=>changes++);
if(control.getState().innate_status!=='bleed'||counter.textContent!==' (1)')throw Error('URL filter not restored');
chips.children.find(el=>el.textContent==='Clear filters').click();
if(control.getState().innate_status!==''||chips.children.length!==0)throw Error('clear failed');
if(!replaced.includes('game=err')||!replaced.includes('build=selected')||replaced.includes('innate_status'))throw Error('selection binding lost');
if(changes!==2)throw Error('filter change did not render');
'''
        subprocess.run(['node','-e',setup+script+checks],check=True,capture_output=True)

    def test_public_calculator_filters_before_returning_results(self):
        from app.questlog_web.soulslike_database_release import api_sl_weapon_rankings
        for game in ('elden_ring','err'):
            response=api_sl_weapon_rankings(RequestFactory().get('/',{
                'game':game,'weapon':['Dagger','Uchigatana'],'affinity':'Blood',
                'innate_status':'bleed','strength':40,'dexterity':40,'arcane':40}))
            self.assertEqual(response.status_code,200)
            rows=json.loads(response.content)['rankings']
            self.assertTrue(rows)
            self.assertTrue(all(row['name']=='Uchigatana' for row in rows))


class BossMatchupWeightTests(SimpleTestCase):
    """Exercise filters on real regulation-backed matchup projections."""

    boss_key = 'Fire Giant (Mountaintops of the Giants)'
    stats = dict.fromkeys((
        'vigor', 'mind', 'endurance', 'strength', 'dexterity',
        'intelligence', 'faith', 'arcane',
    ), 99)

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from app.questlog_web.soulslike_database_release import (
            _boss_matchup_rows, _soulslike_boss_combat,
        )
        cls.regulations = {}
        cls.matchups = {}
        for game, loader in (
            ('elden_ring', _vanilla_builder_regulation),
            ('err', _err_builder_regulation),
        ):
            cls.regulations[game] = loader()
            combat = _soulslike_boss_combat()['games'][game]['bosses'][cls.boss_key]
            cls.matchups[game] = _boss_matchup_rows(
                game, combat, cls.stats, equipped_names=('Dagger',),
                weapon_scope='melee', affinity_scope='Standard',
                include_affinity_details=False,
            )

    def source_weight(self, game, row):
        return self.regulations[game]['weapons'][row['name']][row['affinity']]['weight']

    def test_ranked_and_equipped_rows_preserve_their_variant_weight(self):
        for game, (ranked, equipped) in self.matchups.items():
            with self.subTest(game=game):
                self.assertTrue(ranked)
                self.assertTrue(equipped)
                for row in ranked + equipped:
                    self.assertEqual(row['weight'], self.source_weight(game, row))

    def test_weight_limits_filter_actual_matchup_output_in_rank_order(self):
        for game, (ranked, _) in self.matchups.items():
            dagger_weight = self.regulations[game]['weapons']['Dagger']['Standard']['weight']
            self.assertGreater(dagger_weight, 0)
            for maximum in (0, dagger_weight - 0.1, dagger_weight):
                with self.subTest(game=game, maximum=maximum):
                    expected = [row for row in ranked if self.source_weight(game, row) <= maximum]
                    actual = filter_weapon_rows(ranked, {'max_weight': str(maximum)}, self.stats)
                    self.assertEqual(actual, expected)
                    self.assertEqual(any(row['name'] == 'Dagger' for row in actual), maximum == dagger_weight)
            self.assertEqual(filter_weapon_rows(ranked, {}, self.stats), ranked)

    def test_boss_page_filters_real_rankings(self):
        from django.http import HttpResponse
        from app.questlog_web.soulslike_database_release import soulslike_boss_detail

        for game in self.matchups:
            for maximum in (0, self.regulations[game]['weapons']['Dagger']['Standard']['weight']):
                with self.subTest(game=game, maximum=maximum):
                    request = RequestFactory().get('/', {
                        **self.stats, 'game': game, 'scope': 'melee',
                        'affinity': 'Standard', 'max_weight': str(maximum),
                        'stat_preset': 'custom',
                    })
                    request.session = {}
                    with patch('app.questlog_web.helpers.get_web_user', return_value=None), patch(
                        'app.questlog_web.soulslike_database_release.render', return_value=HttpResponse(),
                    ) as renderer:
                        response = soulslike_boss_detail(request, self.boss_key)
                    self.assertEqual(response.status_code, 200)
                    rows = renderer.call_args.args[2]['rankings']
                    self.assertTrue(all(self.source_weight(game, row) <= maximum for row in rows))
                    if maximum:
                        self.assertTrue(rows)

    def test_matchup_api_filters_real_rankings_for_get_and_post(self):
        from app.questlog_web.soulslike_database_release import api_sl_boss_matchup

        for game in self.matchups:
            for maximum in (0, self.regulations[game]['weapons']['Dagger']['Standard']['weight']):
                for method in ('get', 'post'):
                    with self.subTest(game=game, maximum=maximum, method=method):
                        request = getattr(RequestFactory(), method)('/', {
                            **self.stats, 'game': game, 'boss': self.boss_key,
                            'scope': 'melee', 'affinity': 'Standard',
                            'max_weight': str(maximum),
                        })
                        response = api_sl_boss_matchup(request)
                        self.assertEqual(response.status_code, 200)
                        rows = json.loads(response.content)['rankings']
                        self.assertTrue(all(self.source_weight(game, row) <= maximum for row in rows))
                        if maximum:
                            self.assertTrue(rows)


class VinsReferenceTests(SimpleTestCase):
    def test_game_art_uses_the_supplied_local_asset(self):
        from app.questlog_web.soulslike_games import get_soulslike_game
        from app.questlog_web.landing_context import build_landing_game_capabilities
        expected='/static/questlog_web/vins.0366f4e9a9d9.webp'
        self.assertEqual(get_soulslike_game('erv').cover_url,expected)
        self.assertEqual(build_landing_game_capabilities()['elden_ring_vins']['cover_url'],expected)
        raw=Path('app/questlog_web/static/questlog_web/vins.0366f4e9a9d9.webp').read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(),'0366f4e9a9d9e8a7d108542b7798c906aebcef252794b97aed6002023499bae3')
    def test_installer_rejects_traversal_cross_game_and_bad_checksums(self):
        from app.management.commands import install_erv_release as installer
        from django.core.management.base import CommandError
        for mode in ('traversal','cross_game','checksum'):
            with tempfile.TemporaryDirectory() as directory:
                archive=Path(directory)/'input.zip';root=Path(directory)/'runtime'
                validation=json.dumps({'game':'erv','version':'1.9.1','status':'PASS','failed_checks':[]}).encode()
                entries=[{'path':'validation.json','bytes':len(validation),
                          'sha256':'0'*64 if mode=='checksum' else hashlib.sha256(validation).hexdigest()}]
                manifest={'schema':'questlog.erv-release-manifest.v1','game':'err' if mode=='cross_game' else 'erv',
                          'version':'1.9.1','validation_status':'PASS','file_count':1,'files':entries}
                with ZipFile(archive,'w') as z:
                    z.writestr('erv_1_9_1_site_handoff/manifest.json',json.dumps(manifest))
                    z.writestr('erv_1_9_1_site_handoff/validation.json',validation)
                    if mode=='traversal':z.writestr('erv_1_9_1_site_handoff/../../escape','blocked')
                with patch.object(installer,'ROOT',root),self.assertRaises(CommandError):
                    installer.Command().handle(archive=str(archive),activate=True)
                self.assertFalse((root/'active.json').exists())
                self.assertFalse((Path(directory)/'escape').exists())

    def test_version_counts_namespace_and_order(self):
        from app.elden_ring_vins.release import release, records, record
        from app.questlog_web.soulslike_games import SOULSLIKE_GAMES
        from app.questlog_web.landing_context import build_landing_game_capabilities
        index=release()[1]
        self.assertEqual(index['version'],'1.9.1')
        self.assertEqual(len(records('weapons')),464)
        self.assertEqual(len(records('bosses')),257)
        self.assertTrue(all(r['stable_id'].startswith('erv:') for r in records()))
        self.assertFalse(index['capabilities']['calculations'])
        self.assertIsNone(record('err:weapon:110000'))
        games=[p.key for p in SOULSLIKE_GAMES]
        self.assertEqual(games[games.index('err')+1],'erv')
        landing=list(build_landing_game_capabilities())
        self.assertEqual(landing[landing.index('elden_ring_reforged')+1],'elden_ring_vins')

    def test_route_and_api_record_use_only_vins_data(self):
        from app.elden_ring_vins import views
        from app.elden_ring_vins.release import records, location_page
        from app.corvus_gateway.views import _public_record, _custom_catalog_rows
        item=records('weapons')[0]
        self.assertEqual(resolve(item['detail_url']).func,views.hub)
        result=_public_record('erv',item,include_vins_detail=True)
        self.assertEqual(result['game'],'erv')
        self.assertTrue(result['canonical_url'].endswith(item['detail_url']))
        self.assertTrue(result['data']['calculation_support'])
        self.assertLessEqual(len(result['data']['locations']),25)
        self.assertEqual(len(_custom_catalog_rows('erv')),3762)
        self.assertIsNone(location_page('err:weapon:110000'))
        from django.http import HttpResponse
        request=RequestFactory().get('/');request.session={}
        with patch('app.elden_ring_vins.catalog.render',return_value=HttpResponse()) as renderer, patch('app.questlog_web.helpers.get_web_user',return_value=None):
            views.hub(request,category='weapons',route_id=item['route_id'])
        self.assertEqual(renderer.call_args.args[2]['item']['stable_id'],item['stable_id'])
        self.assertEqual(renderer.call_args.args[1],'questlog_web/er_err_catalog_detail.html')
        self.assertEqual(reverse('questlog_web_soulslike_erv'),'/soulslike/elden-ring-vins/')
