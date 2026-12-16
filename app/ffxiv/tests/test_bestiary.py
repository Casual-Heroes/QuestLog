from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from django.http import Http404
from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase
from django.urls import resolve
from django.utils.html import escape

from app.ffxiv import bestiary
from app.ffxiv.views_collection_catalog import collection_entry, collections_page


class BestiaryTests(SimpleTestCase):
    index = '/ffxiv/collections/beastmaster_bestiary/'

    def request(self, query=''):
        request = RequestFactory().get(self.index, {'q': query})
        request.session = {}
        return request

    def test_public_index_detail_and_art(self):
        page = collections_page(self.request(), bestiary.CATEGORY)
        self.assertEqual(list(bestiary.records()), list(range(1, 51)))
        abilities = set()
        counts = {'Zone': 0, 'Duty': 0, '': 0}
        for key, row in bestiary.records().items():
            card = bestiary.detail(row)
            self.assertEqual(card['url'], f'{self.index}{key}/')
            self.assertContains(page, f'href="{card["url"]}"', count=1)
            match = resolve(card['url'])
            result = match.func(self.request(), **match.kwargs)
            self.assertContains(result, f'href="{self.index}"')
            self.assertContains(result, escape(row['name']))
            self.assertTrue(row['lore'])
            self.assertContains(result, escape(row['lore']))
            self.assertContains(result, card['icon'])
            path = Path(bestiary.__file__).parent / 'static' / 'ffxiv' / 'bestiary' / f'{242000 + key}.webp'
            self.assertEqual(path.read_bytes()[8:12], b'WEBP')
            self.assertNotContains(result, 'data-registered')
            self.assertEqual([a['id'] for a in row['abilities'][2:]], [44934, 46752])
            for skill in row['abilities']:
                self.assertContains(result, escape(skill['name']))
            for skill in row['abilities'][:2]:
                abilities.add(skill['id'])
                self.assertTrue(skill['description'])
                self.assertContains(result, escape(skill['description']))
            counts[row['kind']] += 1
            if row['location']:
                self.assertContains(result, escape(card['quests']))
                filters = parse_qs(urlsplit(card['quests']).query)
                expected = {'zone': [row['location']]} if row['kind'] == 'Zone' else {'duty_id': [str(row['location_id'])]}
                self.assertEqual(filters, expected)
            else:
                self.assertEqual(key, 1)
                self.assertNotIn('quests', card)
                self.assertContains(result, 'Location unknown')
        self.assertEqual(len(abilities), 100)
        self.assertEqual(counts, {'Zone': 37, 'Duty': 12, '': 1})

    def test_navigation(self):
        self.assertContains(collections_page(self.request()), self.index)
        self.assertIn(self.index, render_to_string('questlog_web/ffxiv_tools_hub.html', {}, self.request()))
        context = {'character': {'name': 'Example', 'lodestone_id': '12345'}, 'bestiary_entries': bestiary.cards()}
        html = render_to_string('questlog_web/ffxiv_collection.html', context, self.request())
        self.assertIn('id="tab-bestiary"', html)
        self.assertIn('id="panel-bestiary"', html)
        for key in range(1, 51):
            self.assertIn(f'href="{self.index}{key}/"', html)

    def test_search_and_invalid_entries(self):
        for query in ['cu SITH', 'Relentless Rake']:
            result = collections_page(self.request(query), bestiary.CATEGORY)
            self.assertContains(result, self.index + '1/')
            self.assertNotContains(result, self.index + '2/')
        result = collections_page(self.request('<script>bad()</script>'), bestiary.CATEGORY)
        self.assertNotContains(result, '<script>bad()</script>')
        self.assertContains(result, 'No matching creatures')
        for key in [0, 51, 9999999999]:
            with self.assertRaises(Http404):
                collection_entry(self.request(), bestiary.CATEGORY, key)
