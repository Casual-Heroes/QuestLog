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
            path.read_text(encoding='utf-8')
            for path in (
                template_root / 'base_web.html',
                template_root / 'getting_started.html',
                template_root / 'legacy.html',
                template_root / 'legacy_nominate.html',
                template_root / 'partials/account_menu.html',
                Path(__file__).resolve().parent / 'communities_social/templates/questlog_web/profile.html',
                template_root / 'public_legacy.html',
                Path(__file__).resolve().parent / 'communities_social/templates/questlog_web/public_profile.html',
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
