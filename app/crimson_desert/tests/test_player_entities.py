import inspect
import json
from types import SimpleNamespace
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase, override_settings
from django.template.loader import render_to_string

from app.crimson_desert import views
from app.crimson_desert.player_entities import ENTITY_DOMAINS, entity_rows, entity_detail, localized
from app.corvus_gateway.crimson_desert import crimson_desert_domain, crimson_desert_manifest, CD_SOURCE_DOMAINS
from app.corvus_gateway.views import _public_record, crimson_desert_domain as domain_view


@override_settings(TEMPLATES=[{'BACKEND': 'django.template.backends.django.DjangoTemplates',
    'DIRS': ['app/crimson_desert/templates', 'app/questlog_web/templates'],
    'OPTIONS': {'loaders': [
        ('django.template.loaders.locmem.Loader', {'questlog_web/base_web.html': '{% block web_content %}{% endblock %}'}),
        'django.template.loaders.filesystem.Loader']}}])
class PlayerEntityTests(SimpleTestCase):
    def test_all_database_sections_are_discoverable(self):
        domains = {r['key']: r for r in crimson_desert_manifest()['domains']}
        for section in views.CRIMSON_DESERT_DATABASE_SECTIONS:
            domain = 'packs' if section['key'] == 'equipment' else section['key']
            self.assertIn(domain, domains)
            self.assertGreater(domains[domain]['record_count'], 0)

    def test_every_entity_domain_searches_pages_and_links_to_real_detail(self):
        for category in ENTITY_DOMAINS:
            first = entity_rows(category)[0]
            response = crimson_desert_domain(category, query=first['name'], limit=1)
            self.assertGreater(response['page']['total'], 0)
            result = response['results'][0]
            self.assertIsNotNone(entity_detail(category, result['id']))
            public = _public_record('crimson_desert', {**result, 'type': category})
            self.assertEqual(public['canonical_url'], result['database_url'])
            self.assertEqual(public['browser_action']['url'], result['database_url'])
            self.assertEqual(crimson_desert_domain(category, offset=10**6)['results'], [])

    def test_every_related_link_resolves_in_same_package(self):
        by_key = {(category, r['id']): r for category in ENTITY_DOMAINS for r in entity_rows(category)}
        for row in by_key.values():
            for ref in row['relationships']:
                target = by_key[(ref['category'], ref['id'])]
                self.assertEqual(row['package'], target['package'])
                self.assertEqual(ref['database_url'], target['database_url'])

    def test_projection_contains_no_raw_fields_or_secrets(self):
        rows = [r for category in ENTITY_DOMAINS for r in entity_rows(category)]
        for row in rows:
            self.assertNotIn('fields', row)
            self.assertNotIn('source_record', row)
            self.assertNotIn('provenance', row)
            self.assertFalse(row['name'].isdigit())
            self.assertNotIn('{', row['name'])
        self.assertTrue(all(r['classification'] == 'authored_boss_mission' for r in entity_rows('bosses')))

    def test_reviewed_skill_text_preserves_named_source_variants(self):
        row = next(r for r in entity_rows('skills') if r['name'] == 'Grappling')
        self.assertIn('grapple', row['description'].lower())
        self.assertTrue(row['variants'])
        self.assertEqual(row['skill_revision'], 'player-skills-r3')

    def test_mission_description_resolves_exact_localization_reference(self):
        row = entity_detail('missions', '1001384')
        self.assertEqual(row['name'], 'Shield Constellation')
        self.assertIn('In the night skies over the continent of Pywel', row['description'])

    def test_full_breadcrumb_and_back_links_for_every_category(self):
        for category in ENTITY_DOMAINS:
            first = entity_rows(category)[0]
            request = RequestFactory().get('/'); request.web_user = None
            response = inspect.unwrap(views.crimson_desert_item_detail)(request, category, first['id'])
            self.assertEqual(response.status_code, 200)
            html = response.content.decode()
            self.assertIn('SoulsLike Hub', html)
            self.assertIn('/soulslike/crimson-desert/', html)
            self.assertIn('/soulslike/database/crimson-desert/', html)
            self.assertIn(f'/soulslike/database/crimson-desert/{category}/', html)
            self.assertIn('aria-current="page"', html)

    def test_all_category_pages_have_records_not_placeholders(self):
        for category in ENTITY_DOMAINS:
            request = RequestFactory().get('/', {'package': 'all'}); request.web_user = None
            response = inspect.unwrap(views.crimson_desert_database)(request, category)
            self.assertEqual(response.status_code, 200)
            self.assertNotIn('is still being connected', response.content.decode())
            self.assertIn('Full details', response.content.decode())

    def test_missing_and_foreign_package_identity_does_not_fall_back(self):
        self.assertIsNone(entity_detail('quests', '../1'))
        self.assertIsNone(entity_detail('quests', 'source-YmFzZTox'))
        dlc = entity_rows('quests', package='dlc/dlc_01')
        self.assertTrue(all(r['id'].startswith('dlc_01-') for r in dlc))

    def test_localization_avoids_numeric_names_and_strips_html(self):
        self.assertEqual(localized({'en': None, 'default': '128888'}), '')
        self.assertEqual(localized({'en': '<script>bad</script><br>Text'}), 'bad\nText')
        self.assertEqual(localized({'en': '{StaticInfo:Knowledge:Internal#Ethereal Pathway}'}), 'Ethereal Pathway')

    def test_untrusted_entry_text_is_escaped_not_executed(self):
        row = {**entity_rows('quests')[0], 'name': '<script>alert(1)</script>', 'description': '<img src=x onerror=alert(1)>'}
        html = render_to_string('questlog_web/crimson_desert_item_detail.html', {
            'item': row, 'database_category': 'quests', 'database_section': {'label': 'Quests'}})
        self.assertNotIn('<script>alert(1)</script>', html)
        self.assertNotIn('<img src=x', html)
        self.assertIn('&lt;script&gt;', html)


class PlayerEntityAuthorizationTests(SimpleTestCase):
    @patch('app.corvus_gateway.auth.resolve_api_principal')
    def test_read_scoped_alfador_can_read_entities_but_not_raw_archive(self, resolve):
        from app.lfg.lfg_api_auth import APIPrincipal
        from app.corvus_gateway.auth import CORVUS_READ_SCOPE
        resolve.return_value = APIPrincipal(key='test', actor=SimpleNamespace(id=77, is_admin=False),
            scopes=frozenset({CORVUS_READ_SCOPE}), client_key='test', is_token=True)
        for category in ENTITY_DOMAINS:
            self.assertNotIn(category, CD_SOURCE_DOMAINS)
            response = domain_view(RequestFactory().get('/?limit=1'), category)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(len(json.loads(response.content)['results']), 1)
            self.assertIn('no-store', response.get('Cache-Control', ''))
        for category in ('source-quests', 'source-skills', 'source-knowledge', 'characters'):
            response = domain_view(RequestFactory().get('/'), category)
            self.assertEqual(response.status_code, 403)
