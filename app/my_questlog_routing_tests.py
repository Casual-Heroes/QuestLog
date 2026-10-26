import random
import re
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

from django.http import HttpResponse
from django.http import QueryDict
from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase
from django.urls import reverse

from app.questlog_web import views_auth, views_pages
from app.questlog_web.landing_context import _sample_unique_users
from app.questlog_web import landing_context


class MyQuestLogRoutingTests(SimpleTestCase):
    def setUp(self):
        self.requests = RequestFactory()

    def test_duplicate_discover_route_canonicalizes_to_game_discovery(self):
        response = views_pages.discover(self.requests.get('/discover/'))

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('questlog_web_games'))

    def test_my_questlog_uses_the_personal_workspace_renderer(self):
        request = self.requests.get('/my-questlog/')
        request.web_user = SimpleNamespace(id=7)
        expected = HttpResponse('personal workspace')

        with patch.object(
            views_pages,
            '_render_member_home',
            return_value=expected,
        ) as render_member_home:
            response = views_pages.my_questlog.__wrapped__(request)

        self.assertIs(response, expected)
        render_member_home.assert_called_once_with(request)

    def test_my_questlog_has_its_own_url(self):
        self.assertEqual(reverse('questlog_web_my_questlog'), '/my-questlog/')

    def test_game_discovery_has_a_clear_canonical_url(self):
        self.assertEqual(reverse('questlog_web_games'), '/discover/games/')

    def test_legacy_game_discovery_url_preserves_search(self):
        response = self.client.get(
            '/gameswefound/?q=Final+Fantasy',
            secure=True,
        )

        self.assertEqual(response.status_code, 301)
        self.assertEqual(
            response.url,
            '/discover/games/?q=Final+Fantasy',
        )

    def test_topbar_context_names_the_current_game(self):
        cases = (
            ({'active_page': 'creators'}, 'Featured Creators'),
            ({'active_page': 'ffxiv_fc'}, 'FFXIV · Free Company'),
            ({'active_page': 'survival_hub'}, 'Survival Hub'),
            ({'active_page': 'survival_palworld'}, 'Palworld'),
            ({'active_page': 'shop'}, 'Hero Shop'),
            ({'active_page': 'feed'}, 'Posts'),
            ({'active_page': 'legacy'}, 'Legacy Rank'),
            ({'active_page': 'soulslike_builder', 'builder_game': 'err'}, 'Elden Ring Reforged · Builder'),
            ({'active_page': 'soulslike_mortal_shell_2_tarstones'}, 'Mortal Shell II · Tarstones'),
            ({'active_page': 'soulslike_database', 'database_game': 'remnant_2'}, 'Remnant 2 · Database'),
            ({'active_page': 'soulslike_wicked_armor'}, 'No Rest for the Wicked · Armor'),
        )
        for context, expected in cases:
            with self.subTest(context=context):
                rendered = render_to_string(
                    'questlog_web/partials/topbar_context_label.html',
                    context,
                )
                self.assertEqual(rendered.strip(), expected)

    def test_desktop_topbar_zones_stay_anchored_between_pages(self):
        template_path = (
            Path(views_pages.__file__).resolve().parent
            / 'templates' / 'questlog_web' / 'base_web.html'
        )
        source = template_path.read_text(encoding='utf-8')

        self.assertIn('class="ql-topbar-row flex', source)
        self.assertIn('class="ql-topbar-context flex', source)
        self.assertIn('class="ql-topbar-search relative', source)
        self.assertIn('class="ql-topbar-action ', source)
        # Desktop zones are ordinary flex items: the search field must never be
        # absolutely positioned over the action buttons again.
        search_rule = re.search(
            r'#ql-desktop-header \.ql-topbar-search\s*\{([^}]*)\}', source,
        ).group(1)
        self.assertIn('flex:', search_rule)
        self.assertNotIn('position: absolute', search_rule)
        self.assertNotIn('translate(-50%, -50%)', search_rule)
        # The search field keeps a usable floor however long the page label is.
        self.assertIn('min-width: 14rem;', search_rule)
        action_rule = re.search(
            r'#ql-desktop-header \.ql-topbar-action\s*\{([^}]*)\}', source,
        ).group(1)
        self.assertIn('flex: 0 0 auto', action_rule)

    def test_header_search_keeps_room_when_labels_are_long(self):
        template_path = (
            Path(views_pages.__file__).resolve().parent
            / 'templates' / 'questlog_web' / 'base_web.html'
        )
        source = template_path.read_text(encoding='utf-8')

        def rule(selector, after=0):
            match = re.search(
                re.escape(selector) + r'\s*\{([^}]*)\}', source[after:],
            )
            self.assertIsNotNone(match, selector)
            return match.group(1), after + match.end()

        # The page label is hidden at 1280px and only appears, truncated,
        # from 1440px so it can never squeeze the search field.
        label_rule, end = rule('#ql-desktop-header .ql-topbar-context-label')
        self.assertIn('display: none;', label_rule)
        self.assertIn('@media (min-width: 1440px)', source[end:])
        wide_rule, _end = rule(
            '#ql-desktop-header .ql-topbar-context-label', end,
        )
        for declaration in (
            'display: block;', 'max-width: 9rem;', 'overflow: hidden;',
            'text-overflow: ellipsis;', 'white-space: nowrap;',
        ):
            self.assertIn(declaration, wide_rule)
        username_rule, _end = rule('#ql-desktop-header .ql-topbar-username')
        self.assertIn('max-width: 8rem;', username_rule)
        self.assertIn('text-overflow: ellipsis;', username_rule)
        results_rule, _end = rule('#ql-global-wiki-results')
        self.assertIn('min-width: 20rem;', results_rule)
        self.assertIn('max-width: calc(100vw - 2rem);', results_rule)
        # The classes those rules target are present in the markup.
        self.assertIn('class="ql-topbar-context-label ', source)
        self.assertIn('class="ql-topbar-username ', source)
        # tailwind.min.css has no min-w-56 or min-w-80 utility, so the header
        # must not rely on them (they would silently do nothing).
        for missing in ('min-w-56', 'min-w-80', 'xl:min-w-'):
            header = source[source.index('<header id="ql-desktop-header"'):]
            self.assertNotIn(missing, header[:header.index('</header>')])

    def test_landing_gamer_sample_is_randomized_without_duplicates(self):
        users = [
            SimpleNamespace(id=1),
            SimpleNamespace(id=2),
            SimpleNamespace(id=2),
            SimpleNamespace(id=3),
            SimpleNamespace(id=4),
        ]

        sample = _sample_unique_users(users, limit=3, rng=random.Random(7))

        self.assertEqual(len(sample), 3)
        self.assertEqual(len({user.id for user in sample}), 3)
        self.assertTrue({user.id for user in sample}.issubset({1, 2, 3, 4}))

    def test_landing_group_count_and_public_cards_use_distinct_queries(self):
        source = Path(landing_context.__file__).read_text(encoding='utf-8')

        self.assertIn(
            "context['landing_stats']['groups'] = open_lfg_query.count()",
            source,
        )
        self.assertIn('public_lfg_query = open_lfg_query.filter(', source)
        self.assertIn('WebLFGGroup.allow_network_discovery == True', source)

    def test_registration_query_deterministically_preserves_selected_game(self):
        class Session(dict):
            modified = False

        request = SimpleNamespace(
            method='GET',
            GET=QueryDict(
                'game=Elden+Ring&intent=tracker&destination=soulslike'
                '&next=%2Fmy-questlog%2F&igdb_id=119133&steam_app_id=1245620'
            ),
            session=Session(),
        )

        views_auth._capture_onboarding_query(request)
        state = views_auth._active_onboarding_state(request)

        self.assertTrue(request.session.modified)
        self.assertEqual(state['game'], 'Elden Ring')
        self.assertEqual(state['destination'], 'soulslike')
        self.assertEqual(state['next'], '/my-questlog/')
        self.assertEqual(state['igdb_id'], 119133)
        self.assertEqual(state['steam_app_id'], 1245620)

    def test_selected_game_cta_has_distinct_signed_in_behavior(self):
        rendered = render_to_string(
            'questlog_web/partials/guest_home.html',
            {
                'web_user': SimpleNamespace(id=7),
                'landing_mode': True,
                'landing_gamers': [],
                'featured_communities': [],
                'lfg_groups': [],
                'request': SimpleNamespace(csp_nonce='test-nonce'),
            },
        )

        self.assertIn('id="guest-create-questlog"', rendered)
        self.assertIn('Add to My QuestLog', rendered)
        self.assertIn('/api/library/add/', rendered)
        self.assertIn("window.location.href = '/my-questlog/'", rendered)
