"""Player-only R11 acceptance. Raw preservation is tested separately from use."""
import io
import json
import inspect
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from django.http import Http404
from django.test import SimpleTestCase,RequestFactory,override_settings
from django.template.loader import render_to_string
from app.crimson_desert import release,views,wiki_data
from app.crimson_desert.player_release import player_release
from app.crimson_desert.scripts.install_wiki_release import safe_name,validate_archive
from app.corvus_gateway.crimson_desert import analyze_crimson_desert_item,crimson_desert_domain,crimson_desert_public_catalog_rows
from app.corvus_gateway.build_analysis import BuildAnalysisError
from app.crimson_desert.builds import read_snapshot,normalize_snapshot,present_snapshot


@override_settings(TEMPLATES=[{'BACKEND':'django.template.backends.django.DjangoTemplates',
    'DIRS':['app/crimson_desert/templates','app/questlog_web/templates'],
    'OPTIONS':{'loaders':[
        ('django.template.loaders.locmem.Loader',{'questlog_web/base_web.html':'{% block web_content %}{% endblock %}'}),
        'django.template.loaders.filesystem.Loader']}}])
class PlayerWikiR11Tests(SimpleTestCase):
    def test_external_checksum_and_every_artifact_verified(self):
        receipt=json.loads((wiki_data.ROOT/'installation.json').read_text())
        self.assertEqual(receipt['revision'],'r11')
        self.assertEqual(receipt['artifacts_verified'],12903)
        self.assertTrue(receipt['externally_supplied_checksum'])
        self.assertFalse(receipt['consumer_code_executed'])
        self.assertEqual(receipt['archive_sha256'],wiki_data.ARCHIVE_SHA256)

    def test_player_counts_match_contract(self):
        reader=player_release()
        self.assertEqual(len(reader.catalog()),1661)
        self.assertEqual(len(reader.catalog(category='armor')),639)
        self.assertEqual(len(reader.catalog(package='base')),1460)
        self.assertEqual(len(reader.catalog(package='dlc/dlc_01')),201)

    def test_every_excluded_source_cannot_fall_back_into_player_lookup(self):
        with (wiki_data.ROOT/'site/player-source-exclusions.jsonl').open() as stream:
            excluded=[json.loads(line) for line in stream]
        self.assertEqual(len(excluded),1891)
        for row in excluded:
            self.assertIsNone(player_release().equipment(row['variant_id']))
            self.assertIsNone(release.equipment_detail(wiki_data.public_id(row['variant_id'])))

    def test_kark_andre_ernst_are_absent_from_all_normal_surfaces(self):
        self.assertIsNone(release.equipment_detail('2111117'))
        names=[r['name'].casefold() for r in release.wiki_equipment()]
        for needle in ('kark chain mail','andre chain mail','ernst chain mail'):
            self.assertFalse(any(needle in name for name in names))
        for key in ('2111117','base:iteminfo:2111117'):
            with self.assertRaises(BuildAnalysisError):analyze_crimson_desert_item(item_id=key)
        with self.assertRaises(BuildAnalysisError):analyze_crimson_desert_item(name='Kark Chain Mail')

    def test_excluded_detail_and_builder_routes_are_not_found(self):
        request=RequestFactory().get('/');request.web_user=None
        with self.assertRaises(Http404):inspect.unwrap(views.crimson_desert_item_detail)(request,'armor','2111117')
        response=views.crimson_desert_builder_catalog(RequestFactory().get('/',{'id':'2111117'}))
        self.assertEqual(response.status_code,404)

    def test_historical_excluded_selection_is_preserved_as_unavailable(self):
        snapshot={'name':'Historical build','slots':{'body':{'id':'2111117','tier':1}}}
        normalized,unavailable=read_snapshot(snapshot)
        self.assertFalse(normalized['slots']);self.assertEqual(unavailable[0]['id'],'2111117')
        displayed=present_snapshot(snapshot)
        self.assertIsNone(displayed['slots']['body']['item'])
        self.assertEqual(displayed['unavailable_count'],1)
        self.assertEqual(snapshot['slots']['body']['id'],'2111117')
        with self.assertRaises(ValueError):normalize_snapshot(snapshot)

    def test_generic_alfador_catalog_is_player_only(self):
        rows=crimson_desert_public_catalog_rows()
        gear=[r for r in rows if r['category'] in release.CATEGORY_CLASSES and r['category']!='items']
        self.assertFalse(any(r['id']=='2111117' for r in gear))
        self.assertEqual(len(gear),1661)
        for row in rows:
            self.assertNotIn('source_record',row)
            self.assertNotIn('provenance',row)

    def test_complete_raw_archive_is_preserved(self):
        raw=release.source_equipment()
        self.assertEqual(len(raw),3565)
        self.assertTrue(any(r['id']=='2111117' for r in raw))
        self.assertEqual(wiki_data.metadata()['domains']['raw-equipment'],3565)

    def test_mask_is_kept_without_empty_combat_sections(self):
        mask=release.equipment_detail('1000806')
        self.assertEqual(mask['name'],'Mask');self.assertTrue(mask['description'])
        self.assertFalse(mask['show_stat_cards']);self.assertFalse(mask['show_enhancement_section'])
        self.assertFalse(mask['show_upgrade_comparison']);self.assertTrue(mask['can_use_in_builder'])
        self.assertTrue(mask['stores']);self.assertIn('Smuggler',[s['name'] for s in mask['stores']])
        html=self.render(mask)
        self.assertIn('Where to buy',html);self.assertIn('Smuggler',html)
        for term in ('Enhancement stats','Defense','Attack','Compare','Source and acquisition evidence','passive link'):
            self.assertNotIn(term,html)
        self.assertEqual(analyze_crimson_desert_item(item_id='1000806')['status'],'not_applicable')

    def test_normal_armor_has_positive_defense_and_upgrades(self):
        armor=next(r for r in release.catalog('armor') if r['equip_type']=='Body armor' and r['show_upgrade_comparison'])
        self.assertTrue(any(s['key']=='DPV' and s['value']>0 for s in armor['default_stats_tier']['stats']))
        html=self.render(armor)
        self.assertIn('Enhancement stats',html);self.assertIn('Defense',html)

    def test_public_html_never_dumps_source_debug_metadata(self):
        item=release.equipment_detail('14510')
        html=self.render(item)
        for term in ('Source and acquisition evidence','source_record','provenance','decoder',
                     'base:iteminfo:','source role','passive link'):
            self.assertNotIn(term,html)

    def test_flags_override_nonempty_data(self):
        item={**release.equipment_detail('14510'),'show_stat_cards':False,'show_enhancement_section':False}
        html=self.render(item)
        self.assertNotIn('Defense',html);self.assertNotIn('Enhancement stats',html)

    def test_one_visione_with_five_related_memory_titles(self):
        self.assertEqual(sum(r['name']=='Visione' for r in release.wiki_equipment()),1)
        self.assertEqual(len(release.equipment_detail('14510')['quest_memory_titles']),5)
        self.assertEqual(release.equipment_detail('4334')['id'],'14510')

    def test_family_variants_resolve_only_through_player_map(self):
        for row in release.wiki_equipment():
            for variant in row['variant_ids']:
                self.assertEqual(player_release().equipment(variant)['variant_id'],row['variant_id'])
        herbalist=release.equipment_detail('950026')
        self.assertEqual(len(herbalist['variants']),2)

    def test_stats_use_current_display_values_and_preserve_old_index(self):
        item=release.equipment_detail('15100')
        self.assertEqual(item['stats_by_tier'][0]['name'],'Base')
        self.assertFalse(item['stats_by_tier'][0]['stats'])
        self.assertEqual(item['stats_by_tier'][1]['name'],'Enhance +0')
        attack=analyze_crimson_desert_item(item_id='1000082',enhancement_level=4)
        self.assertEqual(next(s['value'] for s in attack['verified_values'] if s['key']=='DDD'),20)

    def test_display_never_substitutes_zero_for_unknown_or_utility(self):
        for row in release.wiki_equipment():
            for tier in row['stats_by_tier']:
                self.assertTrue(all(s['value']!=0 and s['value'] is not None for s in tier['stats']))

    def test_rng_notes_survive_without_backend_report_dump(self):
        item=release.equipment_detail('1000716')
        self.assertTrue(any('random drops' in note for note in item['acquisition']))
        self.assertNotIn('acquisition_review',item)
        self.assertIn('random drops',self.render(item,'equipment'))

    def test_base_and_dlc_identities_remain_separate(self):
        for package in ('base','dlc/dlc_01'):
            rows=release.catalog('weapons',package=package)
            self.assertTrue(rows);self.assertTrue(all(r['package']==package for r in rows))
            if package!='base':self.assertTrue(all(r['id'].startswith('dlc_01-') for r in rows))

    def test_public_builder_payload_is_uncached_and_honors_flags(self):
        response=views.crimson_desert_builder_catalog(RequestFactory().get('/',{'id':'1000806'}))
        self.assertEqual(response.status_code,200);self.assertIn('no-store',response['Cache-Control'])
        item=json.loads(response.content)['item']
        self.assertFalse(item['show_enhancement_section'])
        for key in ('provenance','field_confidence','source_record','passive_skills','acquisition_review'):
            self.assertNotIn(key,item)

    def test_large_archive_record_remains_available_as_bounded_parts(self):
        result=crimson_desert_domain('raw-equipment',record_index=0,part=0)
        self.assertLessEqual(len(result['chunk']),16000)
        self.assertEqual(result['revision'],'r11')

    def test_unsafe_archive_paths_and_duplicates_rejected(self):
        for name in ('/absolute','../escape','./../escape','folder\\escape','a//b'):
            with self.assertRaises(ValueError):safe_name(name)
        value=io.BytesIO()
        with zipfile.ZipFile(value,'w') as z:z.writestr('./x','a');z.writestr('x','b')
        value.seek(0)
        with zipfile.ZipFile(value) as z:
            with self.assertRaises(ValueError):validate_archive(z,'r11')

    def render(self,item,category='armor'):
        return render_to_string('questlog_web/crimson_desert_item_detail.html',{
            'item':item,'database_category':category,'database_section':{'label':category},
            'release':release.release_status()})
