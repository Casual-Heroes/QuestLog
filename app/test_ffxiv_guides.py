from pathlib import Path

from django.test import SimpleTestCase

from app.questlog_web.views_ffxiv_guides import (
    DISCORD_GUIDES_INVITE,
    JOBS,
    _available_jobs_for_role,
    _job_icon_url,
    _job_icon_id,
    _job_is_available,
)


class FfxivJobGuideRegressionTests(SimpleTestCase):
    def test_original_jobs_use_job_icons_not_prerequisite_class_icons(self):
        self.assertEqual(
            {
                job: _job_icon_id(job)
                for job in ('pld', 'war', 'whm', 'mnk', 'drg', 'brd', 'blm')
            },
            {
                'pld': '19',
                'war': '21',
                'whm': '24',
                'mnk': '20',
                'drg': '22',
                'brd': '23',
                'blm': '25',
            },
        )

    def test_beastmaster_is_available_under_limited_jobs(self):
        self.assertEqual(JOBS['bst']['name'], 'Beastmaster')
        self.assertTrue(_job_is_available('bst'))
        limited_jobs = dict(_available_jobs_for_role('Limited'))
        self.assertIn('blu', limited_jobs)
        self.assertIn('bst', limited_jobs)
        self.assertIn('lds-img.finalfantasyxiv.com', _job_icon_url('bst'))

    def test_job_guide_discussion_links_use_discord(self):
        template_root = (
            Path(__file__).resolve().parent
            / 'questlog_web'
            / 'templates'
            / 'questlog_web'
        )
        for name in (
            'ffxiv_job_guides.html',
            'ffxiv_job_hub.html',
            'ffxiv_guide_detail.html',
        ):
            source = (template_root / name).read_text(encoding='utf-8')
            self.assertIn('discord_channel', source)
            self.assertNotIn('fluxer_channel', source)
            self.assertNotIn('Discuss in Fluxer', source)
        self.assertTrue(DISCORD_GUIDES_INVITE.startswith('https://discord.gg/'))
