from pathlib import Path

from django.template.loader import render_to_string
from django.test import SimpleTestCase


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

    def test_page_uses_questlog_goal_first_onboarding(self):
        html = render_to_string(
            'questlog_web/getting_started.html',
            {'web_user': None},
        )

        self.assertIn('Start with your game.', html)
        self.assertIn('What do you want to do first?', html)
        self.assertIn('Your first 10 minutes', html)
        self.assertIn('How everything works', html)
        self.assertIn('Find people to play with', html)
        self.assertIn('Track a gaming journey', html)
        self.assertIn('Join the community', html)
        self.assertIn('Share or create', html)

    def test_page_documents_major_questlog_features(self):
        html = render_to_string(
            'questlog_web/getting_started.html',
            {'web_user': None},
        )

        for destination in (
            '/library/',
            '/gamers/',
            '/lfg/',
            '/lfg/calendar/',
            '/soulslike/',
            '/soulslike/builder/',
            '/feed/',
            '/creators/',
            '/indie-heroes/',
            '/communities/',
            '/ffxiv/tools/',
            '/survival/',
            '/security/',
        ):
            with self.subTest(destination=destination):
                self.assertIn(f'href="{destination}"', html)

    def test_page_does_not_link_to_fragment_or_api_routes(self):
        html = render_to_string(
            'questlog_web/getting_started.html',
            {'web_user': None},
        )

        self.assertNotIn('href="/discover/people-suggestions/"', html)
        self.assertNotIn('href="/api/', html)

    def test_page_explains_clean_masked_links(self):
        html = render_to_string(
            'questlog_web/getting_started.html',
            {'web_user': None},
        )

        self.assertIn(
            'Highlight the words you want people to see, then paste the URL '
            'over the selected text.',
            html,
        )
        self.assertIn(
            'QuestLog keeps your words as the clean clickable link, just like '
            'Discord.',
            html,
        )
        self.assertNotIn('[Getting Started](', html)

    def test_page_calls_the_long_term_progression_legacy_rank(self):
        html = render_to_string(
            'questlog_web/getting_started.html',
            {'web_user': None},
        )

        self.assertIn('Legacy Rank', html)
        self.assertIn(
            'the legacy you build and leave behind in the community',
            html,
        )
        self.assertNotIn('Community Rank', html)

    def test_page_does_not_copy_reference_branding_or_outdated_direction(self):
        self.assertNotIn('GamerProfiles', self.template)
        self.assertNotIn('Fluxer', self.template)
        self.assertNotIn(chr(0x2014), self.template)
        self.assertNotIn('onclick=', self.template)
        self.assertNotIn('onchange=', self.template)
