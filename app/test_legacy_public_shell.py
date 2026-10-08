from pathlib import Path

from django.test import SimpleTestCase


ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / 'app/templates'


class LegacyPublicShellRegressionTests(SimpleTestCase):
    def test_shared_document_has_no_retired_public_chrome(self):
        source = (TEMPLATES / 'base.html').read_text(encoding='utf-8')

        for retired_label in (
            'Game Guides',
            'Casual Heroes Content',
            'QuestChat',
            'QuestLogBot',
            'Support Us',
        ):
            with self.subTest(retired_label=retired_label):
                self.assertNotIn(retired_label, source)

    def test_information_pages_use_current_questlog_shell(self):
        for filename in (
            'privacy.html',
            'terms.html',
            'contactus.html',
            'security_hof.html',
            'guide_discord.html',
            'guide_fluxer.html',
            'aboutus.html',
        ):
            with self.subTest(filename=filename):
                source = (TEMPLATES / filename).read_text(encoding='utf-8')
                self.assertIn(
                    '{% extends "questlog_web/base_web.html" %}',
                    source,
                )
                self.assertIn('{% block web_content %}', source)

    def test_retired_templates_are_deleted(self):
        for filename in ('guides.html', 'faq.html', 'security.html'):
            with self.subTest(filename=filename):
                self.assertFalse((TEMPLATES / filename).exists())

    def test_retired_routes_permanently_redirect_to_getting_started(self):
        for path in ('/guides/', '/faq/'):
            with self.subTest(path=path):
                response = self.client.get(path, secure=True)
                self.assertEqual(response.status_code, 301)
                self.assertEqual(response['Location'], '/getting-started/')

    def test_about_page_uses_the_discord_invite(self):
        source = (TEMPLATES / 'aboutus.html').read_text(encoding='utf-8')

        self.assertIn('href="{{ discord_invite_url }}"', source)
        self.assertIn('Join Discord', source)
        self.assertNotIn('Join on Fluxer', source)
