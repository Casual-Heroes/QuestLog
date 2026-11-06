"""Performance-path regressions without production writes or browser credentials."""
import json
import subprocess
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase, RequestFactory

from app.questlog_web import soulslike_database_release as calculations
from app.questlog_web.views_pages import api_sl_weapons
from app.test_soulslike_weapon_api import _FakeDb


class WeaponPagePerformanceTests(SimpleTestCase):
    def test_pinned_fact_loaders_are_cached_but_player_results_are_not(self):
        for loader in (calculations._err_builder_regulation, calculations._vanilla_builder_regulation):
            loader.cache_clear()
            self.addCleanup(loader.cache_clear)
            with patch.object(calculations,'apply_builder_release',wraps=calculations.apply_builder_release) as apply:
                first=loader();second=loader()
            self.assertIs(first,second)
            self.assertEqual(apply.call_count,1)
            variant=first['weapons']['Dagger']['Standard']
            before=json.dumps(variant,sort_keys=True)
            low=calculations._regulation_weapon_ar(first,variant,{'strength':10,'dexterity':10},'err' if loader is calculations._err_builder_regulation else 'elden_ring')
            high=calculations._regulation_weapon_ar(first,variant,{'strength':80,'dexterity':80},'err' if loader is calculations._err_builder_regulation else 'elden_ring')
            self.assertGreater(high['ar'],low['ar'])
            self.assertEqual(json.dumps(variant,sort_keys=True),before)

    def test_targeted_rankings_match_full_results_and_bound_calculation_work(self):
        factory=RequestFactory()
        for game in ('err','elden_ring'):
            params={'game':game,'affinity':'Standard','intelligence':40,'arcane':40,
                    'upgrade_scope':'equal','reference_upgrade':18,'reference_max_upgrade':25,
                    'attack_0':1.07,'role_attack_melee_1':1.12,'equip_load_mode':'add',
                    'equip_load_fixed':4,'equip_load_other':0,
                    'equip_physical_curve':'err' if game=='err' else 'vanilla'}
            full=json.loads(calculations.api_sl_weapon_rankings(factory.get('/',params)).content)
            with patch.object(calculations,'_regulation_weapon_ar',wraps=calculations._regulation_weapon_ar) as calc:
                selected=json.loads(calculations.api_sl_weapon_rankings(factory.get('/',{**params,'weapon':'Dagger'})).content)
            expected=[row for row in full['rankings'] if row['name']=='Dagger']
            self.assertEqual(selected['rankings'],expected)
            self.assertLess(calc.call_count,30)
            self.assertEqual(selected['weapon_filter'],['Dagger'])
        for names in (['Dagger']*5,[''],['x'*161]):
            response=calculations.api_sl_weapon_rankings(factory.get('/',{'game':'err','weapon':names}))
            self.assertEqual(response.status_code,400)

    def test_compact_catalog_only_omits_unused_local_preview_and_keeps_builder_default(self):
        @contextmanager
        def session():yield _FakeDb()
        with patch('app.questlog_web.views_pages.get_db_session',side_effect=session):
            full=api_sl_weapons(RequestFactory().get('/',{'game':'err'}))
            compact=api_sl_weapons(RequestFactory().get('/',{'game':'err','compact':'1'}))
        full_data=json.loads(full.content);compact_data=json.loads(compact.content)
        for row in full_data['weapons']:self.assertTrue(row.pop('ar_preview_variant'))
        self.assertEqual(full_data,compact_data)
        self.assertLess(len(compact.content),len(full.content))

    def run_browser(self,script):
        result=subprocess.run(['node','-e',script],text=True,capture_output=True,check=False)
        self.assertEqual(result.returncode,0,result.stderr)

    def source(self):
        return Path('app/questlog_web/templates/questlog_web/soulslike_database.html').read_text()

    def test_catalog_renders_before_calculation_finishes_and_survives_calculation_error(self):
        initialize='async function initialize()'+self.source().split('  async function initialize()',1)[1].split('  function showCalculationError',1)[0]
        self.run_browser("""
        const nodes=new Map();let shown=false,rendered=0,errors=0,items=[],weaponRankingsPending=false;
        const category='weapons',game='err',initialQuery=new URLSearchParams();
        const document={getElementById:id=>{if(!nodes.has(id))nodes.set(id,{classList:{add(){},remove(){if(id==='database-results')shown=true;}}});return nodes.get(id);}};
        const results=document.getElementById('database-results');
        const loadBuild=async()=>{};const loadPayload=async()=>({weapons:[{name:'Dagger'}]});
        const normalize=p=>p.weapons;const render=()=>rendered++;
        const updateBossCombatStatus=()=>{},updateCategoryScope=()=>{},populateFilters=()=>{},applyViewState=()=>{},renderAffinityDetail=()=>{};
        const showCalculationError=()=>errors++;
        let release;let loadWeaponRankings=()=>new Promise(resolve=>{release=resolve;});
        """+initialize+"""
        (async()=>{const running=initialize();await new Promise(setImmediate);
        if(!shown||!rendered||items.length!==1)throw Error('Catalog was blocked behind calculations');
        release();await running;
        loadWeaponRankings=async()=>{throw Error('calculation unavailable');};await initialize();
        if(!shown||errors!==1)throw Error('Calculation failure hid catalog');})();
        """)

    def test_rankings_ignore_late_results_and_cancel_previous_request(self):
        loader='async function loadWeaponRankings()'+self.source().split('  async function loadWeaponRankings()',1)[1].split('  async function initialize()',1)[0]
        self.run_browser("""
        const game='err',category='weapons',items=[];let build=null,weaponRankingsRequestId=0,weaponRankingsController=null,weaponRankingsPending=false;
        let rankings=new Map(),referenceRanking=null,referenceWeapon=null;
        let weaponStats={strength:10};let comparisonAffinityChoices=[],selectedComparisonAffinities=[];
        const referenceLoadout=()=>null,render=()=>{},renderBuildContext=()=>{},renderComparison=()=>{},escapeHtml=String;
        const affinity={value:'best',options:[],insertAdjacentHTML(){}};
        const document={getElementById:()=>({classList:{add(){}},textContent:''})};
        const pending=[];const fetch=(url,options)=>new Promise(resolve=>pending.push({resolve,options}));
        """+loader+"""
        const payload=ar=>({ok:true,json:async()=>({rankings:[{name:'Dagger',ar}],affinity_choices:['Standard'],affinity_scope:'best_verified_variant',upgrade_scope:'maximum',regulation_version:'fixture'})});
        (async()=>{const old=loadWeaponRankings();weaponStats={strength:60};const recent=loadWeaponRankings();
        if(!pending[0].options.signal.aborted)throw Error('Previous fetch not cancelled');
        pending[1].resolve(payload(200));await recent;pending[0].resolve(payload(100));await old;
        if(rankings.get('dagger').ar!==200||weaponRankingsPending)throw Error('Stale result or stuck pending state');})();
        """)

    def test_comparison_requests_are_coalesced_and_only_fetch_selected_weapons(self):
        helper='async function comparisonAffinityRankings(affinityName,selected)'+self.source().split('  async function comparisonAffinityRankings(affinityName,selected)',1)[1].split('  async function renderEldenRingComparison',1)[0]
        self.run_browser("""
        const comparisonRankingCache=new Map(),game='err',weaponStats={strength:40};let calls=[];
        const fetch=(url)=>{let resolve;const promise=new Promise(r=>resolve=r);calls.push({url,resolve});return promise;};
        """+helper+"""
        (async()=>{const selected=[{name:'Dagger'}];const a=comparisonAffinityRankings('Blood',selected);const b=comparisonAffinityRankings('Blood',selected);
        if(calls.length!==1)throw Error('Duplicate in-flight comparison');
        if(new URL(calls[0].url,'https://example.invalid').searchParams.getAll('weapon').join()!=='Dagger')throw Error('Not a targeted request');
        calls[0].resolve({ok:true,json:async()=>({rankings:[{name:'Dagger'}]})});await Promise.all([a,b]);
        const c=comparisonAffinityRankings('Blood',[{name:'Longsword'}]);if(calls.length!==2)throw Error('Selection missing from cache key');
        calls[1].resolve({ok:true,json:async()=>({rankings:[{name:'Longsword'}]})});await c;})();
        """)

    def test_late_comparison_failure_cannot_replace_a_cleared_selection(self):
        helper='async function renderEldenRingComparison(selected,content)'+self.source().split('  async function renderEldenRingComparison(selected,content)',1)[1].split('  async function renderComparison()',1)[0]
        self.run_browser("""
        let comparisonRenderRequestId=0,comparisonAffinityChoices=['Standard'],selectedComparisonAffinities=['Standard'];
        const escapeHtml=String,document={getElementById:()=>({classList:{remove(){}},innerHTML:''})};
        let reject;const comparisonAffinityRankings=()=>new Promise((_,fail)=>reject=fail);
        """+helper+"""
        (async()=>{const content={innerHTML:''};const old=renderEldenRingComparison([{name:'Dagger'}],content);
        await renderEldenRingComparison([],content);content.innerHTML='cleared';reject(Error('old failure'));await old;
        if(content.innerHTML!=='cleared')throw Error('Stale comparison changed selection');})();
        """)
