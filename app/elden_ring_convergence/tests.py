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
