import copy
import inspect
import json
from types import SimpleNamespace
from unittest.mock import patch

from django.http import Http404
from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase, override_settings

from app.crimson_desert import skills, views
from app.crimson_desert.player_entities import entity_detail, entity_rows
from app.corvus_gateway.crimson_desert import crimson_desert_domain, crimson_desert_manifest
from app.corvus_gateway.views import _public_record


@override_settings(TEMPLATES=[{'BACKEND': 'django.template.backends.django.DjangoTemplates',
    'DIRS': ['app/crimson_desert/templates', 'app/questlog_web/templates'],
    'OPTIONS': {'loaders': [
        ('django.template.loaders.locmem.Loader', {'questlog_web/base_web.html': '{% block web_content %}{% endblock %}'}),
        'django.template.loaders.filesystem.Loader']}}])
class ReviewedSkillTests(SimpleTestCase):
    def render(self, row):
        return render_to_string('questlog_web/crimson_desert_skill_detail.html', {
            'item': row, 'skill_characters': skills.CHARACTERS, 'skill_filter_query': 'package=all'})

    def test_verified_counts_and_unexecuted_source_scripts(self):
        receipt = json.loads((skills.ROOT/'installation.json').read_text())
        self.assertEqual(receipt['artifacts_verified'], 16)
        self.assertFalse(receipt['consumer_code_executed'])
        families, aliases = skills.release()
        self.assertEqual(len(families), 340)
        self.assertEqual(len(aliases), 519)
        self.assertEqual(len(skills.catalog(package='base')), 340)
        self.assertEqual(len(skills.catalog(package='dlc/dlc_01')), 340)
        self.assertEqual(len(skills.source_catalog(package='base')), 319)
        self.assertEqual(len(skills.source_catalog(package='dlc/dlc_01')), 26)
        self.assertEqual(len(entity_rows('skills')), 340)

    def test_every_legacy_numeric_alias_and_family_detail_resolves(self):
        families, aliases = skills.release()
        for source, family in aliases.items():
            package, _, number = source.rpartition(':skill:')
            legacy = number if package == 'base' else 'dlc_01-'+number
            self.assertEqual(entity_detail('skills', legacy)['family_id'], family)
            self.assertEqual(skills.skill(source)['family_id'], family)
        for row in skills.catalog():
            request = RequestFactory().get('/'); request.web_user = None
            response = inspect.unwrap(views.crimson_desert_item_detail)(request, 'skills', row['id'])
            self.assertEqual(response.status_code, 200)
            self.assertEqual(skills.skill(row['family_id'])['id'], row['id'])

    def test_sprint_is_one_card_one_description_no_icon_or_single_level_badge(self):
        rows = skills.catalog(query='Sprint')
        sprint = next(row for row in rows if row['name'] == 'Sprint')
        self.assertEqual(sum(row['name'] == 'Sprint' for row in rows), 1)
        self.assertEqual(len(sprint['variants']), 3)
        self.assertEqual(len(sprint['sections']), 1)
        self.assertEqual({skills.skill(n)['id'] for n in ('10017', '10123', '10124')}, {sprint['id']})
        html = self.render(sprint)
        self.assertEqual(html.count('Double-tap Run while running to sprint forward at full speed.'), 1)
        for term in ('[control binding]', 'Maximum authored level', 'Max skill level', '<img', 'base:skill:'):
            self.assertNotIn(term, html)
        request = RequestFactory().get('/', {'q': 'Sprint', 'package': 'base'}); request.web_user = None
        listing = inspect.unwrap(views.crimson_desert_database)(request, 'skills').content.decode()
        self.assertNotIn('cd-icon flex h-14', listing)

    def test_back_hang_keeps_authored_context_without_guessing_buttons(self):
        row = next(r for r in skills.catalog() if r['name'] == 'Back Hang')
        self.assertEqual(row['description'], 'While airborne, latch onto a target to attack or escape danger.')
        html = self.render(row)
        self.assertIn('While airborne', html)
        self.assertNotIn('Max skill level', html)

    def test_character_limits_and_compressed_level_text_are_not_combined(self):
        row = next(r for r in skills.catalog() if r['name'] == 'Armed Combat')
        self.assertIsNone(row['max_level'])
        limits = {tuple(s['characters']): s['max_level'] for s in row['sections']}
        self.assertEqual(limits[('Kliff',)], 6)
        self.assertEqual(limits[('Damiane','Oongka')], 5)
        kliff = next(s for s in row['sections'] if s['characters'] == ['Kliff'])
        self.assertEqual([(r['from_level'], r['to_level']) for r in kliff['level_ranges']], [(1, 1), (2, 5), (6, 6)])
        health = next(r for r in skills.catalog() if r['name'] == 'Health')
        self.assertTrue(all(not s['show_level_details'] and len(s['level_ranges']) == 1 for s in health['sections']))
        html = self.render(row)
        self.assertIn('Max skill level: 6', html)
        self.assertIn('Max skill level: 5', html)

    def test_generic_upgrades_are_nested_under_their_supported_abilities(self):
        rows = skills.catalog()
        self.assertFalse(any(row['name'] in ('Proficiency', 'Expertise') for row in rows))
        upgrades = [v for row in rows for v in row['variants'] if v['section_kind'] == 'upgrade']
        self.assertEqual(len(upgrades), 35)
        self.assertTrue(all(skills.skill(v['source_id']) for v in upgrades))

    def test_unresolved_input_titles_keep_context_without_fabricating_bindings(self):
        row = skills.skill('12030')
        self.assertEqual(row['name'], 'Boost (Horse)')
        for row in skills.catalog():
            self.assertNotIn('{', row['name'])
            self.assertNotIn('[control binding]', row['name'])
            self.assertTrue(all('{' not in variant['name'] for variant in row['variants']))
        self.assertEqual(skills.skill('12008')['name'], 'Sprint (Horse)')

    def test_filters_recompute_only_selected_source_versions(self):
        for package in ('base', 'dlc/dlc_01'):
            for character in skills.CHARACTERS:
                rows = skills.source_catalog(package=package, character=character)
                for row in rows:
                    self.assertEqual(row['packages'], [package])
                    self.assertTrue(all(v['package'] == package and (not v['characters'] or character in v['characters']) for v in row['variants']))
                response = crimson_desert_domain('skills', package=package, character=character, limit=100)
                self.assertEqual(response['page']['total'], len(skills.catalog(character=character)))
                self.assertEqual(response['character'], character)
        self.assertEqual(len(skills.catalog(character='Other owner')),340)
        self.assertIsNone(skills.skill('../../secrets.env'))

    def test_api_exact_alias_lookup_and_manifest_match_site_families(self):
        response = crimson_desert_domain('skills', identity='base:skill:10017')
        self.assertEqual(response['page']['total'], 1)
        self.assertEqual(response['results'][0]['name'], 'Sprint')
        self.assertEqual(response['skill_revision'], skills.REVISION)
        manifest = crimson_desert_manifest()
        self.assertEqual(manifest['player_skills']['named_variants'], 519)
        self.assertEqual(next(r['record_count'] for r in manifest['domains'] if r['key'] == 'skills'), 340)
        row = next(r for r in skills.catalog() if r['name'] == 'Armed Combat')
        public = _public_record('crimson_desert', {**row, 'type': 'skills'})
        self.assertEqual(public['canonical_url'], row['database_url'])
        self.assertEqual(public['data']['sections'][0]['max_level'], row['sections'][0]['max_level'])

    @patch('app.corvus_gateway.auth.resolve_api_principal')
    def test_authenticated_read_endpoint_passes_alias_and_variant_filters(self, resolve):
        from app.lfg.lfg_api_auth import APIPrincipal
        from app.corvus_gateway.auth import CORVUS_READ_SCOPE
        from app.corvus_gateway.views import crimson_desert_domain as domain_view
        resolve.return_value = APIPrincipal(key='test', actor=SimpleNamespace(id=77, is_admin=False),
            scopes=frozenset({CORVUS_READ_SCOPE}), client_key='test', is_token=True)
        request = RequestFactory().get('/', {'id': 'base:skill:10017', 'package': 'base', 'character': 'Kliff'})
        response = domain_view(request, 'skills')
        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        self.assertEqual(payload['page']['total'], 1)
        self.assertEqual(payload['results'][0]['name'], 'Sprint')
        self.assertEqual(payload['results'][0]['packages'], ['base'])
        self.assertEqual(payload['character'], '')
        self.assertEqual(payload['source_package'],'all')
        self.assertIn('no-store', response['Cache-Control'])

    def test_excluded_raw_skills_never_fall_back_to_source_records(self):
        with (skills.ROOT/'review/excluded-source-skills.jsonl').open() as stream:
            rows = [json.loads(line) for line in stream]
        self.assertEqual(len(rows), 1720)
        for row in rows:
            identity = row.get('source_id') or row.get('id')
            self.assertIsNotNone(identity)
            self.assertIsNone(skills.skill(identity))
        request = RequestFactory().get('/'); request.web_user = None
        with self.assertRaises(Http404):
            inspect.unwrap(views.crimson_desert_item_detail)(request, 'skills', '999999')

    def test_related_tree_links_resolve_without_claiming_unlock_requirements(self):
        for row in skills.catalog():
            for link in row['related_skills']:
                self.assertEqual(skills.skill(link['id'])['database_url'], link['database_url'])
        row = next(r for r in skills.catalog() if r['related_skills'])
        self.assertNotIn('mandatory unlock prerequisites', self.render(row))

    def test_alias_validation_rejects_missing_foreign_and_duplicate_mappings(self):
        families = [json.loads(line) for line in (skills.ROOT/skills.FEEDS['skills']).read_text().splitlines()]
        aliases = [json.loads(line) for line in (skills.ROOT/skills.FEEDS['aliases']).read_text().splitlines()]
        for altered in (aliases[:-1], [*aliases, aliases[0]], [{**aliases[0], 'family_id': 'skill-family:missing'}, *aliases[1:]]):
            with self.assertRaises(ValueError):
                skills.validate_catalog(families, altered)

    def test_variant_text_is_escaped_and_not_rendered_as_instructions(self):
        row = copy.deepcopy(skills.skill('10017'))
        row['description'] = '<script>alert(1)</script>'
        html = self.render(row)
        self.assertNotIn('<script>alert(1)', html)
        self.assertIn('&lt;script&gt;', html)

    def test_baeklangs_power_obsolete_filters_do_not_hide_available_text(self):
        identity = 'baeklang-s-power-81e2eb9d'
        for package in ('base','dlc/dlc_01','all','obsolete'):
            row=skills.skill(identity,package=package,character='Damiane')
            self.assertEqual(row['packages'],['base'])
            self.assertIsNone(row['selected_character'])
            self.assertFalse(row['show_character_filter'])
            request=RequestFactory().get('/',{'package':package,'character':'Damiane'});request.web_user=None
            response=inspect.unwrap(views.crimson_desert_item_detail)(request,'skills',identity)
            self.assertEqual(response.status_code,200)
            html=response.content.decode()
            self.assertIn('While in Focus, bring together the powers of the Baeklang and Heuklang.',html)
            for text in ('No variant','Base-authored','DLC-authored','name="package"','name="character"','Maximum authored','Content filters select'):
                self.assertNotIn(text,html)
            result=crimson_desert_domain('skills',identity=identity,package=package,character='Damiane')
            self.assertEqual(result['page']['total'],1)
            self.assertEqual(result['character'],'')

    def test_character_filter_mismatch_clears_selection_without_404_or_mislabel(self):
        row=next(r for r in skills.catalog() if r['characters']==['Kliff'] and all(v['characters'] for v in r['variants']))
        for character in ('Damiane','obsolete','all',' KLIFF '):
            request=RequestFactory().get('/',{'character':character,'package':'../../source'});request.web_user=None
            response=inspect.unwrap(views.crimson_desert_item_detail)(request,'skills',row['id'])
            self.assertEqual(response.status_code,200)
            self.assertNotIn('No variant',response.content.decode())
            self.assertIsNone(skills.skill(row['id'],character=character)['selected_character'])
        with self.assertRaises(Http404):
            inspect.unwrap(views.crimson_desert_item_detail)(request,'skills','not-a-known-family')

    def test_all_versions_detail_shows_the_actual_base_skill(self):
        identity = 'baeklang-s-power-81e2eb9d'
        for parameters in ({}, {'package': 'base'}, {'package': 'all'}):
            request = RequestFactory().get('/', parameters); request.web_user = None
            response = inspect.unwrap(views.crimson_desert_item_detail)(request, 'skills', identity)
            self.assertEqual(response.status_code, 200)
            self.assertNotIn('No variant matches these filters', response.content.decode())

    def test_r3_page_renames_redirect_and_retired_helpers_never_fall_back(self):
        pages=[json.loads(line) for line in (skills.ROOT/skills.FEEDS['pages']).read_text().splitlines()]
        retired=[json.loads(line) for line in (skills.ROOT/skills.FEEDS['retired']).read_text().splitlines()]
        self.assertEqual((len(pages),len(retired)),(17,7))
        for alias in pages:
            canonical=skills.skill(alias['family_id'])
            for identity in (alias['alias_id'],alias['alias_slug']):
                self.assertEqual(skills.skill(identity)['id'],canonical['id'])
                request=RequestFactory().get('/',{'package':'dlc/dlc_01','character':'obsolete'});request.web_user=None
                response=inspect.unwrap(views.crimson_desert_item_detail)(request,'skills',identity)
                self.assertEqual(response.status_code,301)
                self.assertTrue(response['Location'].endswith('/skills/'+canonical['id']+'/'))
        for row in retired:
            for identity in (row['id'],row['slug'],*row['source_ids']):
                self.assertIsNone(skills.skill(identity))
                self.assertEqual(crimson_desert_domain('skills',identity=identity)['page']['total'],0)
                request=RequestFactory().get('/');request.web_user=None
                with self.assertRaises(Http404):inspect.unwrap(views.crimson_desert_item_detail)(request,'skills',identity)

    def test_r3_public_list_has_no_source_package_controls_or_technical_copy(self):
        for package in ('base','dlc/dlc_01','all','obsolete'):
            request=RequestFactory().get('/',{'package':package,'character':'all'});request.web_user=None
            response=inspect.unwrap(views.crimson_desert_database)(request,'skills')
            html=response.content.decode()
            self.assertEqual(response.status_code,200)
            self.assertIn('340 matching records',html)
            for text in ('name="package"','Base-authored','DLC-authored','All source versions','Maximum authored'):
                self.assertNotIn(text,html)

    def test_r3_exact_presentation_section_counts_and_selectors(self):
        rows=skills.catalog()
        self.assertEqual(sum(len(row['sections']) for row in rows),409)
        self.assertEqual(sum(row['show_character_filter'] for row in rows),12)
        for row in rows:
            html=self.render(row)
            self.assertEqual('name="character"' in html,row['show_character_filter'])
            self.assertNotIn('Related variants are grouped',html)
            self.assertNotIn('name="package"',html)
            if row['show_description']:
                for section in row['sections']:
                    if section['description']==row['description']:self.assertFalse(section['show_description'])

    def test_r3_every_public_alias_survives_obsolete_filters_and_description_search(self):
        families,aliases=skills.release()
        for source,family in aliases.items():
            for package in ('all','base','dlc/dlc_01','obsolete'):
                row=skills.skill(source,package=package,character='obsolete')
                self.assertEqual(row['family_id'],family)
                self.assertIsNone(row['selected_character'])
            for variant in families[family]['variants']:
                self.assertIn(family,{r['family_id'] for r in skills.catalog(query=variant['description'])})

    def test_r3_horse_names_are_distinct_and_character_choices_keep_their_limits(self):
        horse=skills.skill('12008')
        self.assertEqual(horse['name'],'Sprint (Horse)')
        self.assertNotEqual(horse['id'],skills.skill('10017')['id'])
        armed=next(r for r in skills.catalog() if r['name']=='Armed Combat')
        for character,maximum in (('kliff',6),(' DAMIANE ',5),('oongka',5)):
            row=skills.skill(armed['id'],character=character)
            self.assertEqual(row['max_level'],maximum)
            self.assertEqual(row['selected_character'],character.strip().title())
            self.assertTrue(row['show_character_filter'])

    def test_r3_alias_validation_rejects_foreign_duplicate_and_retired_targets(self):
        families=list(skills.release()[0].values())
        aliases=[json.loads(line) for line in (skills.ROOT/skills.FEEDS['aliases']).read_text().splitlines()]
        pages=[json.loads(line) for line in (skills.ROOT/skills.FEEDS['pages']).read_text().splitlines()]
        retired=[json.loads(line) for line in (skills.ROOT/skills.FEEDS['retired']).read_text().splitlines()]
        for invalid in ([*pages,pages[0]],[{**pages[0],'family_id':'skill-family:missing'},*pages[1:]],
                        [{**pages[0],'alias_slug':'../../private'},*pages[1:]]):
            with self.assertRaises(ValueError):skills.validate_page_aliases(families,aliases,invalid,retired)
        altered=[{**retired[0],'source_ids':[aliases[0]['source_id']]},*retired[1:]]
        with self.assertRaises(ValueError):skills.validate_page_aliases(families,aliases,pages,altered)
