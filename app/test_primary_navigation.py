import re
from pathlib import Path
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
        self.assertEqual(html.count('>My Journeys</span>'), 1)
        self.assertEqual(html.count('>My Builds</span>'), 1)

    def test_soulslike_disclosure_contains_public_tools(self):
        html = self.render_navigation()
        for path in (
            '/soulslike/',
            '/soulslike/builder/',
            '/soulslike/builds/',
            '/soulslike/community-runs/',
            '/soulslike/guides/',
            '/soulslike/leaderboards/',
            '/soulslike/tracker/',
        ):
            self.assertIn(f'href="{path}"', html)
        self.assertNotIn('href="/soulslike/checklist/"', html)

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

    def test_player_discovery_is_inside_community_group(self):
        html = self.render_navigation()
        community = html.index('>Community</p>')
        communities = html.index('>Communities</span>')
        find_players = html.index('>Find Players</span>')
        groups_forming = html.index('>Groups Forming</span>')
        game_hubs = html.index('>Game Hubs</p>')
        my_questlog = html.index('>My QuestLog</p>')
        self.assertLess(community, communities)
        self.assertLess(communities, find_players)
        self.assertLess(find_players, groups_forming)
        self.assertLess(groups_forming, game_hubs)
        self.assertLess(game_hubs, my_questlog)
        self.assertNotIn('>Find Players</p>', html)

    def test_community_navigation_includes_network_leaderboard(self):
        html = self.render_navigation(active_page='leaderboard')
        self.assertIn('href="/leaderboard/"', html)
        self.assertIn('>Leaderboards</span>', html)

    def test_getting_started_is_a_top_level_mobile_navigation_item(self):
        html = self.render_navigation(active_page='getting_started')
        home_position = html.index('>Home</span>')
        getting_started_position = html.index('>Getting Started</span>')
        community_position = html.index('>Community</p>')

        self.assertLess(home_position, getting_started_position)
        self.assertLess(getting_started_position, community_position)
        self.assertIn('href="/getting-started/"', html)
        self.assertIn('aria-current="page"', html)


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
        shortcuts = self.template.split(
            '<nav aria-label="QuestLog shortcuts"',
            1,
        )[1].split('</nav>', 1)[0]

        self.assertIn("questlog_web_getting_started", shortcuts)
        self.assertLess(
            shortcuts.index('Getting Started'),
            shortcuts.index('More'),
        )
        self.assertEqual(
            shortcuts.count("questlog_web_getting_started"),
            1,
        )

    def test_find_players_is_nested_under_community(self):
        shortcuts = self.template.split(
            '<nav aria-label="QuestLog shortcuts"',
            1,
        )[1].split('</nav>', 1)[0]
        community_dropdown = shortcuts.split(
            '<div class="relative" data-ql-dropdown>',
            1,
        )[1].split(
            '<a href="{% url \'questlog_web_games\' %}"',
            1,
        )[0]

        self.assertIn('Community', community_dropdown)
        self.assertIn("questlog_web_communities", community_dropdown)
        self.assertIn("questlog_web_gamers", community_dropdown)
        self.assertIn('Find Players', community_dropdown)

    def test_signed_in_members_can_reopen_the_public_questlog_overview(self):
        shortcuts = self.template.split(
            '<nav aria-label="QuestLog shortcuts"',
            1,
        )[1].split('</nav>', 1)[0]

        self.assertIn("{% url 'questlog_web_home' %}", shortcuts)
        self.assertIn('Explore QuestLog', shortcuts)

    def test_feedback_page_keeps_shared_dropdown_initializer(self):
        feedback = (
            Path(__file__).resolve().parent
            / 'questlog_web'
            / 'templates'
            / 'questlog_web'
            / 'feedback.html'
        ).read_text(encoding='utf-8')
        extra_js = feedback.split('{% block extra_js %}', 1)[1]

        self.assertIn('{{ block.super }}', extra_js)
        self.assertLess(
            extra_js.index('{{ block.super }}'),
            extra_js.index('<script nonce="{{ request.csp_nonce }}">'),
        )

    def test_every_base_web_page_keeps_shared_javascript(self):
        """A page-specific extra_js block must not replace header behavior."""
        app_root = Path(__file__).resolve().parent
        template_roots = (
            app_root / 'questlog_web' / 'templates',
            app_root / 'templates',
        )
        offenders = []
        for template_root in template_roots:
            for path in template_root.rglob('*.html'):
                source = path.read_text(encoding='utf-8')
                if not re.search(
                    r'{%\s+extends\s+["\']questlog_web/base_web\.html["\']\s+%}',
                    source,
                ):
                    continue
                marker = '{% block extra_js %}'
                if marker not in source:
                    continue
                extra_js = source.split(marker, 1)[1].split(
                    '{% endblock %}', 1,
                )[0]
                if '{{ block.super }}' not in extra_js:
                    offenders.append(str(path.relative_to(app_root)))

        self.assertEqual(
            offenders,
            [],
            'These pages replace the shared header JavaScript: '
            + ', '.join(offenders),
        )


class FeedCreateExperienceTests(SimpleTestCase):
    def feed_template(self):
        return (
            Path(__file__).resolve().parent
            / 'questlog_web'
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
        self.assertIn('>New Players', template)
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
