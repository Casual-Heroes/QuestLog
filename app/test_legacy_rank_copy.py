from pathlib import Path

from django.test import SimpleTestCase


class LegacyRankCopyTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        template_root = (
            Path(__file__).resolve().parent
            / 'questlog_web'
            / 'templates'
            / 'questlog_web'
        )
        cls.legacy_template = (template_root / 'legacy.html').read_text(
            encoding='utf-8',
        )
        cls.public_legacy_template = (
            template_root / 'public_legacy.html'
        ).read_text(encoding='utf-8')
        cls.interface_templates = '\n'.join(
            (template_root / relative_path).read_text(encoding='utf-8')
            for relative_path in (
                'base_web.html',
                'getting_started.html',
                'legacy.html',
                'legacy_nominate.html',
                'partials/web_sidebar.html',
                'profile.html',
                'public_legacy.html',
                'public_profile.html',
            )
        )

    def test_legacy_pages_explain_what_the_rank_represents(self):
        self.assertIn(
            'The legacy you build and leave behind in the QuestLog community.',
            self.legacy_template,
        )
        self.assertIn(
            'Legacy Rank reflects the legacy someone builds and leaves behind '
            'in the community',
            self.public_legacy_template,
        )

    def test_primary_interface_uses_legacy_rank_name_consistently(self):
        self.assertIn('Legacy Rank', self.interface_templates)
        self.assertNotIn('Community Rank', self.interface_templates)
        self.assertNotIn('Legacy Mark', self.interface_templates)
