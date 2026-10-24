from pathlib import Path
from django.template.loader import render_to_string
from django.test import SimpleTestCase

from app.questlog_web.hero_points_catalog import hero_point_earning_guide


class GettingStartedPageTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.template = (
            Path(__file__).resolve().parent
            / 'questlog_web'
            / 'templates'
            / 'questlog_web'
            / 'getting_started.html'
        ).read_text(encoding='utf-8')

    def render_page(self):
        return render_to_string(
            'questlog_web/getting_started.html',
            {
                'web_user': None,
                'fluxer_invite_url': 'https://fluxer.gg/zplS0MwI',
            },
        )

    def test_page_starts_from_current_navigation_and_user_goal(self):
        html = self.render_page()

        for copy in (
            'Start with what you want to do next.',
            'What are you here to do?',
            'Your first 10 minutes',
            'My QuestLog is your return dashboard',
            'Builds',
            'Journeys',
            'Game Hubs',
            'Play Together',
        ):
            with self.subTest(copy=copy):
                self.assertIn(copy, html)

    def test_page_links_to_current_product_destinations(self):
        html = self.render_page()

        for destination in (
            '/my-questlog/',
            '/library/',
            '/soulslike/my-builds/',
            '/soulslike/runs/',
            '/game-hubs/',
            '/feed/',
            '/lfg/',
            '/gamers/',
            '/lfg/calendar/',
            '/lfg/create/',
            '/communities/',
            '/creators/',
            '/profile/',
            '/ffxiv/tools/',
            '/survival/',
            '/privacy/',
        ):
            with self.subTest(destination=destination):
                self.assertIn(f'href="{destination}"', html)

    def test_page_explains_my_questlog_return_value(self):
        html = self.render_page()

        for copy in (
            'what you are doing, what comes next',
            'a completed Journey',
            'a fresh randomized mix of visible player and community posts',
            'community updates',
            'upcoming sessions',
        ):
            with self.subTest(copy=copy):
                self.assertIn(copy, html)

    def test_page_teaches_play_together_contract(self):
        html = self.render_page()

        for copy in (
            'Groups, Players, Schedule, and My Activity',
            'gaming platform, voice service, and communication preference',
            'home-community delivery',
            'QuestLog Network broadcast',
            'Network broadcasting is always explicit.',
        ):
            with self.subTest(copy=copy):
                self.assertIn(copy, html)

    def test_page_teaches_journey_and_build_contract(self):
        html = self.render_page()

        for copy in (
            'Journeys remember the goal. Builds support the Journey.',
            'A new game or New Game Plus is normally a new Journey.',
            'A Build can connect to its Journey',
            'Publishing one does not silently publish the other.',
        ):
            with self.subTest(copy=copy):
                self.assertIn(copy, html)

    def test_page_keeps_learningos_and_experiments_inside_labs(self):
        html = self.render_page()

        self.assertIn(
            'LearningOS is not a creator feature and remains inside Labs.',
            html,
        )
        self.assertIn(
            'CreatorOS, LearningOS, Stream Arena experiments',
            html,
        )
        self.assertNotIn('/learning/', html)

    def test_page_uses_the_fluxer_community_invite(self):
        html = self.render_page()

        self.assertIn('href="https://fluxer.gg/zplS0MwI"', html)
        self.assertIn('fluxer-favicon.png', html)
        self.assertIn('Join QuestLog on Fluxer', html)
        for copy in (
            '/bot/discord/',
            '/bot/fluxer/',
            'discord.com/oauth2/authorize',
            'web.fluxer.app/oauth2/authorize',
            'fab fa-discord',
        ):
            with self.subTest(copy=copy):
                self.assertNotIn(copy, self.template)

    def test_page_does_not_link_to_api_routes(self):
        html = self.render_page()

        self.assertNotIn('href="/api/', html)

    def test_page_explains_clean_masked_links(self):
        html = self.render_page()

        self.assertIn(
            'Highlight words and paste a URL to create a clean masked link.',
            html,
        )
        self.assertNotIn('[Getting Started](', html)

    def test_page_calls_long_term_progression_legacy_rank(self):
        html = self.render_page()

        self.assertIn('Legacy Rank', html)
        self.assertIn(
            'the legacy you build and leave behind in the community',
            html,
        )
        self.assertNotIn('Community Rank', html)

    def test_page_avoids_outdated_branding_and_inline_handlers(self):
        self.assertNotIn('GamerProfiles', self.template)
        self.assertNotIn('WardenBot', self.template)
        self.assertNotIn(chr(0x2014), self.template)
        self.assertNotIn('onclick=', self.template)
        self.assertNotIn('onchange=', self.template)

    def test_public_templates_never_expose_internal_bot_names(self):
        template_root = (
            Path(__file__).resolve().parent
            / 'questlog_web'
            / 'templates'
        )
        for template in template_root.rglob('*.html'):
            source = template.read_text(encoding='utf-8').casefold()
            with self.subTest(template=str(template)):
                self.assertNotIn('wardenbot', source)
                self.assertNotIn('warden bot', source)
                self.assertNotIn('questlogfluxer', source)

        self.assertNotIn(
            'wardenbot',
            repr(hero_point_earning_guide()).casefold(),
        )
