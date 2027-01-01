from unittest.mock import patch

from django.contrib.staticfiles import finders
from django.test import SimpleTestCase
from django.urls import reverse

from app.questlog_web.hub_access import _default_policy

from .catalog import named_records, public_shops
from .views import CATEGORIES


@patch('app.questlog_web.hub_access.load_hub_access_policy', side_effect=_default_policy)
class ConvergenceHubTests(SimpleTestCase):
    def test_hub_uses_reforged_template_with_convergence_cover_and_links(self, _hub_policy):
        response = self.client.get(reverse('questlog_web_soulslike_convergence'), secure=True)
        self.assertContains(response, 'The Convergence')
        self.assertContains(response, 'convergence.0c6caa4848a6.jpg')
        self.assertTemplateUsed(response, 'elden_ring_reforged/home.html')
        self.assertNotContains(response, '?game=err')
        for category in CATEGORIES:
            self.assertContains(response, reverse('questlog_web_convergence_category', args=[category]))

    def test_reference_resolves_exact_public_ids_in_each_category(self, _hub_policy):
        for category in CATEGORIES:
            with self.subTest(category=category):
                entries = public_shops() if category == 'shops' else named_records(category)
                identifier = next(iter(entries))
                url = reverse('questlog_web_convergence_category', args=[category])
                response = self.client.get(url, {'id': identifier}, secure=True)
                self.assertRedirects(
                    response, reverse('questlog_web_convergence_detail', args=[category, identifier]),
                    fetch_redirect_response=False,
                )
                self.assertEqual(self.client.get(url, {'id': 'invalid'}, secure=True).status_code, 404)
        self.assertEqual(self.client.get(reverse('questlog_web_convergence_category', args=['npcs']), secure=True).status_code, 404)

    def test_game_hubs_links_to_the_convergence(self, _hub_policy):
        response = self.client.get(reverse('questlog_web_game_hubs'), secure=True)
        self.assertContains(response, reverse('questlog_web_soulslike_convergence'))
        cover = 'questlog_web/hub-covers/elden-ring-convergence-portrait.8283c80db9fe.webp'
        self.assertContains(response, f'/static/{cover}')
        self.assertNotContains(response, 'ql-art-wide')
        self.assertIsNotNone(finders.find(cover))


class GreatswordGuideTests(SimpleTestCase):
    marker = 'convergence:guide:weapons:4000000'

    def results(self, **params):
        import json
        from django.test import RequestFactory
        from .views import map_markers

        response = map_markers(RequestFactory().get('/', params))
        self.assertEqual(response.status_code, 200)
        return [row for row in json.loads(response.content)['markers'] if row['id'] == self.marker]

    def test_search_and_focus(self):
        from .views import pickup_index

        rows = self.results(q='GrEaTsWoRd', kinds='weapon', category='weapons')
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row['label'], 'Greatsword')
        self.assertEqual(row['description'], 'Guide location · activation unverified')
        self.assertIn('Caelem Ruins', row['how_to_get'])
        self.assertTrue(row['url'].endswith('/weapons/4000000/'))
        self.assertNotIn('loot', row)
        self.assertNotIn(('weapons', 4000000), pickup_index())
        self.assertEqual(self.results(marker=self.marker), rows)
        self.assertEqual(self.results(q='Greatsword'), rows)

    def test_position_and_exclusions(self):
        rows = self.results(layer='lands_between', x_min=5025, x_max=5026, y_min=6233, y_max=6234)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]['x'], rows[0]['y']), (5025.676, 6233.745))
        self.assertFalse(self.results(x_max=1, y_max=1))
        for args in ({'category': 'armor'}, {'kinds': 'pickup'}, {'kinds': 'boss'}):
            self.assertFalse(self.results(q='Greatsword', **args))

    def test_no_guide_without_evidence_or_with_verified_pickup(self):
        from .views import greatsword_guide_marker, world_data

        self.assertIsNone(greatsword_guide_marker({}))
        with patch('app.elden_ring_convergence.views.pickup_index', return_value={('weapons', 4000000): [1]}):
            self.assertIsNone(greatsword_guide_marker(world_data()))
