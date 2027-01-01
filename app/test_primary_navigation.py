import re
from pathlib import Path
from types import SimpleNamespace

from bs4 import BeautifulSoup
from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase


class PrimaryNavigationHubTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.user = SimpleNamespace(
            is_admin=False, is_mod=False, is_vip=False,
            is_banned=False, is_disabled=False,
        )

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

    def test_game_hubs_and_community_are_accessible_disclosures(self):
        html = self.render_navigation()
        self.assertEqual(html.count('data-ql-disclosure>'), 2)
        self.assertEqual(html.count('data-ql-disclosure-trigger'), 2)
        self.assertEqual(html.count('data-ql-disclosure-panel'), 2)
        for key in ('game_hubs', 'community'):
            self.assertIn(f'id="primary-{key}-trigger"', html)
            self.assertIn(f'aria-controls="primary-{key}-panel"', html)
            self.assertIn(f'id="primary-{key}-panel"', html)

    def test_navigation_has_six_primary_player_decisions(self):
        nav = BeautifulSoup(self.render_navigation(), 'html.parser')
        primary = nav.select(
            'nav > div > a.nav-item, nav > div > [data-ql-disclosure] > div:first-child > a.nav-item'
        )
        self.assertEqual([link.get_text(strip=True) for link in primary], [
            'My QuestLog', 'Builds', 'Journeys', 'Game Hubs', 'Community',
            'Profile',
        ])

    def test_deep_game_tools_move_inside_hubs(self):
        html = self.render_navigation()
        self.assertIn('href="/game-hubs/"', html)
        self.assertIn('fa-gamepad', html)
        self.assertNotIn('fa-grid-2', html)
        self.assertIn('href="/soulslike/"', html)
        self.assertIn('href="/mmo/"', html)
        self.assertIn('<span>MMO Hub</span>', html)
        self.assertNotIn('href="/ffxiv/tools/"', html)
        self.assertIn('href="/survival/"', html)
        self.assertNotIn('/ffxiv/tools/housing/', html)
        self.assertNotIn('/soulslike/tracker/', html)
        self.assertNotIn('/survival/palworld/', html)

    def test_active_game_page_opens_game_hubs(self):
        for active_page in ('ffxiv_tools', 'mmo_hub', 'wow_forever'):
            with self.subTest(active_page=active_page):
                html = self.render_navigation(active_page=active_page)
                self.assertRegex(
                    html,
                    r'id="primary-game_hubs-trigger"[\s\S]+?aria-expanded="true"',
                )
                self.assertRegex(html, r'href="/mmo/"\s+aria-current="page"')
                self.assertNotRegex(
                    html,
                    r'id="primary-game_hubs-panel"[^>]*class="hidden ',
                )

    def test_navigation_does_not_add_inline_event_handlers(self):
        html = self.render_navigation()
        self.assertIsNone(re.search(r'\son(?:click|change|keydown)=', html))

    def test_primary_order_starts_with_resume_and_ends_with_identity(self):
        html = self.render_navigation()
        positions = [html.index(f'<span>{label}</span>') for label in (
            'My QuestLog', 'Builds', 'Journeys', 'Game Hubs', 'Community',
            'Profile',
        )]
        self.assertEqual(positions, sorted(positions))

    def test_builds_is_a_direct_destination_before_journeys(self):
        html = self.render_navigation(active_page='sl_my_builds')
        self.assertIn('href="/soulslike/my-builds/"', html)
        self.assertLess(
            html.index('<span>Builds</span>'),
            html.index('<span>Journeys</span>'),
        )
        self.assertIn('aria-current="page"', html)

    def test_help_and_updates_are_utility_links(self):
        html = self.render_navigation()
        self.assertIn('href="/getting-started/"', html)
        self.assertIn('href="/whats-new/"', html)
        self.assertIn('href="/aboutus/"', html)
        self.assertIn('<span>About QuestLog</span>', html)
        self.assertIn('href="https://ko-fi.com/casualheroes"', html)
        self.assertIn('target="_blank" rel="noopener"', html)
        self.assertIn('fa-coffee', html)
        self.assertIn('<span>Support Us</span>', html)
        self.assertNotIn('href="/leaderboard/"', html)

    def test_play_together_is_one_community_destination(self):
        html = self.render_navigation(active_page='gamers')
        self.assertEqual(html.count('<span>Play Together</span>'), 1)
        self.assertNotIn('<span>Players</span>', html)
        self.assertRegex(
            html,
            r'id="primary-community-trigger"[\s\S]+?aria-expanded="true"',
        )

    def test_public_journeys_and_runs_are_in_the_community_menu(self):
        signed_in_user = self.user
        for user in (None, signed_in_user):
            self.user = user
            for page, url in (
                ('sl_community_runs', '/soulslike/community-runs/'),
                ('soulslike_builds_browse', '/soulslike/builds/'),
            ):
                with self.subTest(signed_in=user is not None, page=page):
                    nav = BeautifulSoup(self.render_navigation(active_page=page), 'html.parser')
                    community = nav.select_one('#primary-community-panel')
                    self.assertEqual(nav.select_one('#primary-community-trigger')['aria-expanded'], 'true')
                    self.assertNotIn('hidden', community['class'])
                    links = {link.get_text(strip=True): link['href'] for link in community.select('a')}
                    self.assertEqual(list(links)[-4:], ['Player Hubs', 'Journeys', 'Builds', 'Creators'])
                    self.assertEqual(links['Journeys'], '/soulslike/community-runs/')
                    self.assertEqual(links['Builds'], '/soulslike/builds/')
                    self.assertEqual([link['href'] for link in community.select('a[aria-current="page"]')], [url])

    def test_labs_is_one_conditional_destination(self):
        self.assertNotIn('QuestLog Labs', self.render_navigation())
        self.user.is_vip = True
        html = self.render_navigation()
        self.assertEqual(html.count('href="/labs/"'), 1)
        self.assertNotIn('href="/creatoros/"', html)
        self.assertNotIn('href="/learningos/"', html)


class DesktopHeaderNavigationTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.template = (
            Path(__file__).resolve().parent
            / 'questlog_web'
            / 'templates'
            / 'questlog_web'
            / 'base_web.html'
        ).read_text(encoding='utf-8')

    def test_getting_started_is_visible_before_more(self):
        navigation = (
            Path(__file__).resolve().parent
            / 'questlog_web/templates/questlog_web/partials/'
            / 'web_primary_navigation.html'
        ).read_text(encoding='utf-8')
        self.assertIn("questlog_web_getting_started", navigation)
        self.assertEqual(navigation.count("questlog_web_getting_started"), 1)

    def test_desktop_density_uses_responsive_root_adjustments(self):
        self.assertIn('@media (min-width: 1024px)', self.template)
        self.assertRegex(
            self.template,
            r'@media \(min-width: 1024px\)\s*\{\s*html\s*\{\s*'
            r'font-size:\s*93%;',
        )
        self.assertNotIn('font-size: 96%;', self.template)
        self.assertNotIn('font-size: 91%;', self.template)
        self.assertIn('body { font-size: 16px; line-height: 24px; }', self.template)
        self.assertIn('.text-sm { font-size: 14px; line-height: 20px; }', self.template)
        self.assertIn('.leading-6 { line-height: 24px; }', self.template)
        self.assertNotIn('zoom:', self.template)
        self.assertNotIn('transform: scale(0.', self.template)

    def test_sidebar_navigation_labels_are_larger_than_metadata(self):
        navigation = (
            Path(__file__).resolve().parent
            / 'questlog_web/templates/questlog_web/partials/'
            / 'web_primary_navigation.html'
        ).read_text(encoding='utf-8')
        self.assertGreaterEqual(navigation.count('text-[15px]'), 4)
        self.assertIn('text-[13px] leading-5', navigation)
        self.assertIn('text-[11px] font-bold uppercase', navigation)

    def test_labs_products_are_not_promoted_from_public_surfaces(self):
        template_root = (
            Path(__file__).resolve().parent
            / 'questlog_web/templates/questlog_web'
        )
        creators = (
            Path(__file__).resolve().parent
            / 'communities_social/templates/questlog_web/creators.html'
        ).read_text(encoding='utf-8')
        navigation = (
            template_root / 'partials/web_primary_navigation.html'
        ).read_text(encoding='utf-8')
        for source in (creators, navigation):
            self.assertNotIn('questlog_web_learning_os', source)
            self.assertNotIn('questlog_web_creator_os', source)
            self.assertNotIn('Open LearningOS', source)


class FeedCreateExperienceTests(SimpleTestCase):
    def feed_template(self):
        return (
            Path(__file__).resolve().parent
            / 'communities_social'
            / 'templates'
            / 'questlog_web'
            / 'feed.html'
        ).read_text(encoding='utf-8')

    def test_feed_keeps_full_composer_visible_and_create_opens_menu(self):
        template = self.feed_template()
        self.assertIn(
            'id="composer-card" class="overflow-hidden rounded-xl',
            template,
        )
        self.assertIn(
            'data-csp-click="openQuestlogCreate()"',
            template,
        )
        self.assertNotIn(
            'data-csp-click="openQuestlogCreate(\'post\')"',
            template,
        )

    def test_feed_tabs_appear_before_the_composer(self):
        template = self.feed_template()
        self.assertLess(
            template.index('data-feed-tab="global"'),
            template.index('id="composer-card"'),
        )

    def test_new_players_replaces_newcomer_posts(self):
        template = self.feed_template()
        self.assertIn('data-feed-tab="new_players"', template)
        self.assertRegex(template, r'>\s*New Players\s*<')
        self.assertIn('mode=new_players', template)
        self.assertNotIn('No newcomer posts yet', template)

    def test_emoji_category_does_not_depend_on_global_event(self):
        template = self.feed_template()
        self.assertIn(
            'function showEmojiCategory(cat, selectedButton = null)',
            template,
        )
        self.assertIn('data-emoji-category="gaming"', template)
        self.assertNotIn(
            "event.target.closest('.emoji-cat-btn').className",
            template,
        )

    def test_composer_pickers_have_direct_button_bindings(self):
        template = self.feed_template()
        for button_id, panel_id in (
            ('feed-gif-picker-button', 'gif-picker'),
            ('feed-emoji-picker-button', 'emoji-picker'),
            ('feed-game-picker-button', 'game-search-row'),
        ):
            with self.subTest(button_id=button_id):
                self.assertIn(f'id="{button_id}"', template)
                self.assertIn(f'aria-controls="{panel_id}"', template)

        self.assertIn('bindComposerPickerButtons();', template)
        self.assertIn(
            "button.addEventListener('click', event =>",
            template,
        )
        self.assertNotIn(
            'data-csp-click="toggleGifPicker()"',
            template,
        )
        self.assertNotIn(
            'data-csp-click="toggleEmojiPicker()"',
            template,
        )
        self.assertNotIn(
            'data-csp-click="toggleGameSearch()"',
            template,
        )

    def test_feed_composer_initializes_after_late_script_execution(self):
        template = self.feed_template()
        self.assertIn("if (document.readyState === 'loading')", template)
        self.assertIn(
            "document.addEventListener('DOMContentLoaded', "
            "initializeFeedPage, {once: true})",
            template,
        )
        self.assertIn('else {\n  initializeFeedPage();\n}', template)

    def test_feed_format_controls_use_touch_safe_click_events(self):
        template = self.feed_template()
        start = template.index(
            "composer.querySelectorAll('[data-feed-format]')"
        )
        end = template.index("const imageInput", start)
        binding = template[start:end]
        self.assertIn("button.addEventListener('click'", binding)
        self.assertNotIn("button.addEventListener('mousedown'", binding)

    def test_global_composer_format_controls_use_touch_safe_click_events(self):
        script = (
            Path(__file__).resolve().parent
            / 'questlog_web/static/questlog_web/global_create.js'
        ).read_text(encoding='utf-8')
        start = script.index(
            "document.querySelectorAll('[data-global-format]')"
        )
        end = script.index(
            "document.getElementById('questlog-global-clear-game')",
            start,
        )
        binding = script[start:end]
        self.assertIn("button.addEventListener('click'", binding)
        self.assertNotIn("button.addEventListener('mousedown'", binding)
