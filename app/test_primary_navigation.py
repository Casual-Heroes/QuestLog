import re
from types import SimpleNamespace

from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase


class PrimaryNavigationHubTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.user = SimpleNamespace(is_admin=False, is_mod=False)

    def render_navigation(self, active_page='discover'):
        request = self.factory.get('/discover/')
        request.session = {}
        return render_to_string(
            'questlog_web/partials/web_primary_navigation.html',
            {
                'request': request,
                'web_user': self.user,
                'active_page': active_page,
            },
        )

    def test_each_game_hub_is_an_accessible_disclosure(self):
        html = self.render_navigation()
        self.assertEqual(html.count('data-ql-disclosure>'), 3)
        self.assertEqual(html.count('data-ql-disclosure-trigger'), 3)
        self.assertEqual(html.count('data-ql-disclosure-panel'), 3)
        for hub in ('soulslike', 'ffxiv', 'survival'):
            self.assertIn(f'id="game-hub-{hub}-trigger"', html)
            self.assertIn(
                f'aria-controls="game-hub-{hub}-panel"',
                html,
            )
            self.assertIn(f'id="game-hub-{hub}-panel"', html)
            self.assertIn(
                f'aria-labelledby="game-hub-{hub}-trigger"',
                html,
            )

    def test_personal_soulslike_links_remain_only_in_my_questlog(self):
        html = self.render_navigation()
        self.assertEqual(html.count('href="/soulslike/runs/"'), 1)
        self.assertEqual(html.count('href="/soulslike/my-builds/"'), 1)
        self.assertEqual(html.count('>My Runs</span>'), 1)
        self.assertEqual(html.count('>My Builds</span>'), 1)

    def test_soulslike_disclosure_contains_public_tools(self):
        html = self.render_navigation()
        for path in (
            '/soulslike/',
            '/soulslike/builder/',
            '/soulslike/builds/',
            '/soulslike/community-runs/',
            '/soulslike/checklist/',
            '/soulslike/guides/',
            '/soulslike/leaderboards/',
            '/soulslike/tracker/',
        ):
            self.assertIn(f'href="{path}"', html)

    def test_ffxiv_disclosure_contains_every_tools_hub_destination(self):
        html = self.render_navigation()
        for path in (
            '/ffxiv/',
            '/ffxiv/apply/',
            '/ffxiv/tools/',
            '/ffxiv/tools/collection/',
            '/ffxiv/tools/deep-dungeon/',
            '/ffxiv/tools/fc/',
            '/ffxiv/tools/field-ops/',
            '/ffxiv/tools/gathering/',
            '/ffxiv/tools/housing/',
            '/ffxiv/tools/hunt-board/',
            '/ffxiv/tools/job-guides/',
            '/ffxiv/tools/market-board/',
            '/ffxiv/tools/ocean-fishing/',
            '/ffxiv/tools/resets/',
            '/ffxiv/tools/triple-triad/',
        ):
            self.assertIn(f'href="{path}"', html)

    def test_survival_disclosure_contains_hub_servers_and_game_hubs(self):
        html = self.render_navigation()
        self.assertIn('href="/survival/"', html)
        self.assertIn('href="/hosted-games/"', html)
        self.assertIn('href="/survival/palworld/"', html)

    def test_active_hub_opens_while_other_hubs_stay_collapsed(self):
        html = self.render_navigation(active_page='ffxiv_housing')
        self.assertRegex(
            html,
            r'id="game-hub-ffxiv-trigger"[\s\S]+?aria-expanded="true"',
        )
        self.assertNotRegex(
            html,
            r'id="game-hub-ffxiv-panel"[^>]*class="hidden ',
        )
        self.assertRegex(
            html,
            r'id="game-hub-soulslike-trigger"[\s\S]+?'
            r'aria-expanded="false"',
        )
        self.assertRegex(
            html,
            r'id="game-hub-soulslike-panel"[^>]*class="hidden ',
        )

    def test_navigation_does_not_add_inline_event_handlers(self):
        html = self.render_navigation()
        self.assertIsNone(re.search(r'\son(?:click|change|keydown)=', html))
