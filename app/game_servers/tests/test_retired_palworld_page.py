from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase
from django.urls import Resolver404, resolve


class RetiredPalworldPageTests(SimpleTestCase):
    def test_palworld_url_does_not_resolve(self):
        with self.assertRaises(Resolver404):
            resolve('/survival/palworld/', urlconf='app.questlog_web.urls')

    def test_survival_hub_keeps_enshrouded_without_palworld_link(self):
        request = RequestFactory().get('/survival/')
        html = render_to_string('questlog_web/survival_hub.html', request=request)

        self.assertIn('href="/survival/enshrouded/"', html)
        self.assertNotIn('/survival/palworld/', html)

    def test_network_leaderboard_omits_palworld_snapshot_section(self):
        request = RequestFactory().get('/leaderboard/')
        html = render_to_string('questlog_web/leaderboard.html', request=request)

        self.assertIn('QuestLog Leaderboards', html)
        self.assertNotIn('Palworld top catchers', html)
        self.assertNotIn('/survival/palworld/', html)
