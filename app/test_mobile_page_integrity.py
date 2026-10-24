import re
from pathlib import Path

from django.test import SimpleTestCase


TEMPLATE_ROOT = (
    Path(__file__).resolve().parent
    / 'questlog_web'
    / 'templates'
    / 'questlog_web'
)


class MobilePageIntegrityTests(SimpleTestCase):
    standalone_templates = {
        '_agent_access_bootstrap.html',
        '_creator_agent_chat.html',
        '_game_agent_boss_chat.html',
        '_map_game_switcher.html',
        'maintenance.html',
        'sl_overlay_collection.html',
        'sl_overlay_combined.html',
        'sl_overlay_deaths.html',
        'sl_overlay_hollow.html',
        'sl_overlay_mortality.html',
        'stream_arena_scene_bridge.html',
    }

    def test_full_page_templates_use_the_responsive_site_shell(self):
        missing_shell = []
        for template in TEMPLATE_ROOT.glob('*.html'):
            if template.name in self.standalone_templates:
                continue
            source = template.read_text(encoding='utf-8')
            if '{% extends ' not in source:
                missing_shell.append(template.name)

        self.assertEqual(missing_shell, [])

    def test_page_links_do_not_open_fragment_or_json_endpoints(self):
        broken_links = []
        anchor_pattern = re.compile(
            r'<a\b[^>]*\bhref=(?P<quote>["\'])(?P<href>[^"\']+)'
            r'(?P=quote)',
            re.IGNORECASE,
        )
        for template in TEMPLATE_ROOT.rglob('*.html'):
            source = template.read_text(encoding='utf-8')
            for match in anchor_pattern.finditer(source):
                href = match.group('href')
                if (
                    href.startswith('/api/')
                    or href.startswith('/discover/people-suggestions/')
                ):
                    broken_links.append(
                        f'{template.relative_to(TEMPLATE_ROOT)}: {href}'
                    )

        self.assertEqual(broken_links, [])

    def test_shared_shell_constrains_mobile_content_width(self):
        source = (
            TEMPLATE_ROOT / 'base_web.html'
        ).read_text(encoding='utf-8')

        self.assertIn(
            'id="ql-main-content" class="flex-1 min-w-0 '
            'overflow-x-hidden pb-20 md:pb-0',
            source,
        )
        self.assertIn(
            'aria-label="Mobile QuestLog navigation"',
            source,
        )

    def test_find_players_and_calendar_have_mobile_layouts(self):
        gamers = (
            Path(__file__).resolve().parent
            / 'communities_social/templates/questlog_web/gamers.html'
        ).read_text(encoding='utf-8')
        calendar = (
            Path(__file__).resolve().parent
            / 'lfg/templates/questlog_web/lfg_calendar.html'
        ).read_text(encoding='utf-8')

        self.assertIn('grid grid-cols-1 sm:grid-cols-2', gamers)
        self.assertIn(
            'grid grid-cols-2 sm:grid-cols-4 border-b',
            gamers,
        )
        self.assertIn(
            'grid grid-cols-2 sm:grid-cols-4',
            calendar,
        )
        self.assertIn('class="calendar-days"', calendar)
