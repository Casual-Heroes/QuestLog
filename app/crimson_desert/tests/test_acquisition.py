import copy
import hashlib
import json

from django.template.loader import render_to_string
from django.test import SimpleTestCase, override_settings

from app.crimson_desert import acquisition, release, wiki_data
from app.crimson_desert.player_release import player_release
from app.corvus_gateway.crimson_desert import analyze_crimson_desert_item, crimson_desert_domain, crimson_desert_manifest


@override_settings(TEMPLATES=[{'BACKEND': 'django.template.backends.django.DjangoTemplates',
    'DIRS': ['app/crimson_desert/templates', 'app/questlog_web/templates'],
    'OPTIONS': {'loaders': [
        ('django.template.loaders.locmem.Loader', {'questlog_web/base_web.html': '{% block web_content %}{% endblock %}'}),
        'django.template.loaders.filesystem.Loader']}}])
class AcquisitionAdditionTests(SimpleTestCase):
    def render(self, item):
        return render_to_string('questlog_web/crimson_desert_item_detail.html', {
            'item': item, 'database_category': 'armor', 'database_section': {'label': 'Armor'}})

    def test_verified_stage_matches_sealed_baseline_and_no_code_executed(self):
        receipt = json.loads((acquisition.ROOT / 'installation.json').read_text())
        self.assertEqual(receipt['artifacts_verified'], 12)
        self.assertFalse(receipt['consumer_code_executed'])
        self.assertEqual(receipt['archive_sha256'], acquisition.ARCHIVE_SHA256)
        self.assertEqual(hashlib.sha256((wiki_data.ROOT / 'site/site-manifest.json').read_bytes()).hexdigest(), wiki_data.MANIFEST_SHA256)

    def test_exact_coverage_and_existing_guidance_preserved(self):
        current = {r['variant_id']: r for r in release.wiki_equipment()}
        self.assertEqual(len(current), 1661)
        self.assertEqual(sum(bool(r['acquisition']) or bool(r['acquisition_routes']) for r in current.values()), 1346)
        self.assertEqual(sum(bool(r['initial_crafting_recipes']) for r in current.values()), 761)
        for old in player_release().catalog():
            row = current[old['variant_id']]
            self.assertTrue({acquisition.display_text(note) for note in old['acquisition']}.issubset(row['acquisition']))
            for key in ('name', 'description', 'slots', 'prices', 'icon_url', 'builder_eligible', 'can_use_in_builder', 'default_stats_tier'):
                self.assertEqual(old[key], row[key])

    def test_validation_rejects_changes_to_stats_visibility_identity_or_removed_guidance(self):
        old = copy.deepcopy(player_release().catalog()[:1])
        for field, value in [('name', 'Changed'), ('show_stat_cards', False), ('variant_id', 'base:iteminfo:999'), ('stats_by_tier', []), ('acquisition', [])]:
            before = copy.deepcopy(old)
            if field == 'acquisition':
                before[0]['acquisition'] = ['Original note']
            after = copy.deepcopy(before); after[0][field] = value
            if before == after:
                after[0][field] = not value
            with self.assertRaises(ValueError):
                acquisition.validate_equipment(before, after)

    def test_all_excluded_sources_remain_unavailable_and_visione_stays_single(self):
        with (wiki_data.ROOT / 'site/player-source-exclusions.jsonl').open() as stream:
            for line in stream:
                row = json.loads(line)
                self.assertIsNone(release.equipment_detail(wiki_data.public_id(row['variant_id'])))
        self.assertEqual(sum(r['name'] == 'Visione' for r in release.wiki_equipment()), 1)
        self.assertEqual(release.equipment_detail('4334')['id'], '14510')

    def test_crafting_is_separate_from_enhancement_and_fee_stays_unknown(self):
        item = release.equipment_detail('8501')
        recipe = item['initial_crafting_recipes'][0]
        self.assertEqual(recipe['station'], 'Smithy')
        self.assertIsNone(recipe['fee'])
        self.assertEqual(recipe['materials'][0]['name'], 'Abyss Cell')
        self.assertEqual(recipe['materials'][0]['count'], 30)
        self.assertEqual(recipe['material_groups'][0]['count'], 3)
        self.assertTrue(item['recipes'])
        self.assertTrue(all(r['kind'] == 'crafting' for r in item['initial_crafting_recipes']))

    def test_blueprint_container_shop_chain_is_player_readable(self):
        item = release.equipment_detail('1000335')
        html = self.render(item)
        for text in ('Scarecrow Cloak Blueprint', 'Hay', 'Cloth Piece', 'Craft this item', 'Crafting fee not verified'):
            self.assertIn(text, html)
        ring = self.render(release.equipment_detail('620011'))
        self.assertIn('Wooden Box', ring)
        self.assertIn('Pailune Beighen Provisioner', ring)
        for forbidden in ('Store_Bei_General', 'base:iteminfo:', 'provenance', 'source_record'):
            self.assertNotIn(forbidden, ring)

    def test_api_exposes_routes_recipes_links_and_manifest_revision(self):
        payload = analyze_crimson_desert_item(item_id='8501', enhancement_level=0)
        item = payload['item']
        self.assertEqual(item['acquisition_revision'], 'acquisition-r1')
        self.assertTrue(any(r['type'] == 'refinement' for r in item['acquisition']['methods'] if 'type' in r))
        self.assertTrue(any(r.get('kind') == 'crafting' for r in item['acquisition']['methods']))
        self.assertTrue(item['initial_crafting_recipes'][0]['links'])
        self.assertIsNone(item['acquisition']['world_location'])
        manifest = crimson_desert_manifest()['acquisition_additions']
        self.assertEqual(manifest['coverage']['newly_with_route'], 510)
        self.assertEqual(manifest['coverage']['still_without_route'], 315)

    def test_only_existing_other_item_pages_are_enriched_by_exact_package(self):
        items = release.catalog('items', package='all')
        self.assertEqual(len(items), 2682)
        self.assertEqual(sum(bool(r.get('acquisition_routes')) for r in items), 1047)
        example = next(r for r in items if r.get('acquisition_routes'))
        domain = crimson_desert_domain('items', query=example['name'], limit=100)
        self.assertTrue(any(r['id'] == example['id'] and r.get('acquisition_routes') for r in domain['results']))
        unqualified = acquisition.enrich({'name': 'Unknown'}, 'iteminfo:' + example['source_id'])
        self.assertNotIn('acquisition_routes', unqualified)

    def test_no_probability_or_runtime_grant_invented_or_candidates_promoted(self):
        for item in acquisition.projection()['items'].values():
            for route in item['acquisition_routes']:
                self.assertIsNone(route['probability'])
                self.assertFalse(route['runtime_observed'])
                self.assertFalse(route['confirmed_pickup'])
                self.assertNotIn('candidate', route['kind'])
                self.assertNotIn('source', route)
        with self.assertRaises(ValueError):
            acquisition.public_routes([{'kind': 'object_source_candidate'}])
        with self.assertRaises(ValueError):
            acquisition.public_routes([{'kind': 'shop', 'confirmed_pickup': True}])

    def test_literal_notes_and_blueprint_names_are_escaped(self):
        item = copy.deepcopy(release.equipment_detail('8501'))
        item['acquisition_routes'][0]['instructions'] = '<script>alert(1)</script>'
        item['initial_crafting_recipes'][0]['name'] = '<img src=x onerror=alert(1)>'
        html = self.render(item)
        self.assertNotIn('<script>alert(1)', html)
        self.assertNotIn('<img src=x', html)
        self.assertIn('&lt;script&gt;', html)
