from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.http import HttpResponse
from django.test import RequestFactory
from django.template.loader import render_to_string
from django.test import SimpleTestCase, override_settings
from django.urls import resolve

from app import views


GUEST_HOME = (
    Path(__file__).parent
    / 'questlog_web/templates/questlog_web/partials/guest_home.html'
)
MEMBER_HOME = (
    Path(__file__).parent
    / 'questlog_web/templates/questlog_web/partials/member_home.html'
)
TEMPLATE_ROOTS = (
    Path(__file__).parent / 'templates',
    Path(__file__).parent / 'questlog_web/templates',
)


class GuestOnboardingTests(SimpleTestCase):
    def test_questlog_templates_do_not_use_em_dashes(self):
        offenders = []
        for template_root in TEMPLATE_ROOTS:
            for path in template_root.rglob('*.html'):
                if '—' in path.read_text(encoding='utf-8'):
                    offenders.append(str(path.relative_to(template_root)))

        self.assertEqual(
            offenders, [],
            f'QuestLog user-facing templates contain em dashes: {offenders}',
        )

    @patch('app.views.render', return_value=HttpResponse('home'))
    @patch(
        'app.questlog_web.landing_context.build_landing_journey_showcases',
        return_value={'elden_ring_reforged': {'name': 'Public Journey'}},
    )
    @override_settings(ALLOWED_HOSTS=['questlog.casual-heroes.com'])
    def test_signed_in_member_can_open_product_home(
        self, _build_showcases, render,
    ):
        request = RequestFactory().get(
            '/', HTTP_HOST='questlog.casual-heroes.com',
        )
        member = SimpleNamespace(
            id=42,
            username='member',
            steam_id='',
        )
        with patch(
            'app.questlog_web.helpers.get_web_user', return_value=member,
        ):
            response = views.home(request)

        self.assertEqual(response.status_code, 200)
        render.assert_called_once()
        self.assertEqual(render.call_args.args[1], 'questlog_web/landing.html')
        self.assertIs(render.call_args.args[2]['web_user'], member)

    def test_signed_in_landing_cta_opens_my_questlog(self):
        html = render_to_string('questlog_web/landing.html', {
            'web_user': SimpleNamespace(id=42, username='member'),
            'active_page': 'home',
            'landing_journey_showcase': {},
            'landing_game_capabilities': {},
            'landing_game_capabilities_json': '{}',
            'landing_planned_games': [],
        })

        self.assertIn('href="/my-questlog/"', html)
        self.assertIn('Open My QuestLog', html)
        self.assertNotIn('Create free QuestLog', html)

    def test_onboarding_interaction_route_is_registered(self):
        match = resolve('/api/onboarding/interaction/')
        self.assertEqual(match.url_name, 'questlog_web_api_onboarding_interaction')

    def test_guest_home_starts_with_game_and_real_intentions(self):
        source = GUEST_HOME.read_text(encoding='utf-8')

        self.assertIn('href="#supported-games"', source)
        self.assertIn('Find your game', source)
        self.assertIn('role="combobox"', source)
        self.assertIn('role="listbox"', source)
        self.assertIn("event.key === 'ArrowDown'", source)
        self.assertIn('Choose your game.', source)
        self.assertIn('landing_game_capabilities.values|dictsort:"name"', source)
        self.assertIn('Open Game Hub', source)
        self.assertIn('capability.actions', source)
        self.assertIn('Open the SoulsLike Hub', source)
        self.assertNotIn("var journeyHref = '/soulslike/runs/'", source)
        self.assertNotIn("next: '/soulslike/runs/'", source)
        self.assertNotIn(
            "action('/soulslike/tracker/', 'route', 'Start a Journey'",
            source,
        )
        self.assertIn('Find Players', source)
        self.assertIn('Find Communities', source)
        self.assertIn('/api/onboarding/interaction/', source)
        self.assertIn('onboarding_game_selected', source)
        self.assertIn('onboarding_intent_selected', source)
        self.assertIn('onboarding_action_started', source)
        self.assertIn("typeof window.csrfFetch !== 'function'", source)
        self.assertIn("document.addEventListener('DOMContentLoaded'", source)
        self.assertNotIn(
            "\n  trackOnboarding('onboarding_viewed'",
            source,
        )
        self.assertNotIn('See Supported Games', source)

    def test_quick_game_choices_are_specific_and_find_players_opens_people(self):
        guest_source = GUEST_HOME.read_text(encoding='utf-8')
        member_source = MEMBER_HOME.read_text(encoding='utf-8')

        self.assertNotIn('data-guest-game="Palworld"', guest_source)
        self.assertNotIn('Palworld', member_source)
        self.assertIn(
            "{% url \"questlog_web_gamers\" %}?game=' + encodedGame + '#by-game'",
            guest_source,
        )
        self.assertGreaterEqual(
            guest_source.count(
                "{% url \"questlog_web_gamers\" %}?game=' + encodedGame + '#by-game'"
            ),
            4,
        )
        self.assertIn("{% url 'questlog_web_gamers' %}", member_source)
        self.assertIn('Discover QuestLog players', member_source)

        self.assertNotIn('data-guest-game="Survival Games"', guest_source)
        self.assertIn('landing_game_capabilities.values|dictsort:"name"', guest_source)
        self.assertIn('game.cover_url', guest_source)
        self.assertIn('game.hub_href', guest_source)
        self.assertIn('game.capabilities', guest_source)
        self.assertIn('landing_planned_games', guest_source)
        self.assertIn('id="landing-game-capabilities"', guest_source)
        self.assertIn('type="application/json"', guest_source)
        my_questlog_source = (
            Path(__file__).parent
            / 'questlog_web/templates/questlog_web/my_questlog_guest.html'
        ).read_text(encoding='utf-8')
        self.assertIn('Your private work on this device', my_questlog_source)
        self.assertIn('Workspace preview, not your data', my_questlog_source)
        self.assertIn('window.QuestLogDeviceJourneyVault', my_questlog_source)
        self.assertNotIn('data-my-questlog-game=', my_questlog_source)
        self.assertNotIn('my-questlog-game-search', my_questlog_source)
        self.assertNotIn('data-questlog-survival-destination', member_source)

    def test_guest_home_template_renders(self):
        html = render_to_string(
            'questlog_web/partials/guest_home.html',
            {
                'landing_mode': True,
                'landing_stats': {'gamers': 0, 'groups': 0, 'communities': 0},
                'landing_gamers': [],
                'lfg_groups': [],
                'featured_communities': [],
                'live_streamers': [],
                'recently_streamed': [],
            },
        )

        self.assertIn('id="landing-game-search"', html)
        self.assertNotIn('id="landing-game-search-toggle"', html)
        self.assertIn('role="combobox"', html)
        self.assertIn('aria-expanded="false"', html)
        self.assertNotRegex(html, r'id="landing-game-search" class="hidden [^"]+"')
        self.assertIn('/api/onboarding/interaction/', html)
        self.assertNotIn('Casual Heroes for adult gamers', html)

    def test_public_onboarding_uses_questlog_identity(self):
        source = GUEST_HOME.read_text(encoding='utf-8')

        self.assertIn("Track what you did, what you're building,", source)
        self.assertIn('and what comes next.', source)
        self.assertIn(
            'Stop reopening a game and trying to remember where you left off',
            source,
        )
        self.assertIn(
            'helps you find a group when you need one', source,
        )
        self.assertNotIn('See how Journeys work', source)
        self.assertNotIn('Keep what you play', source)
        self.assertNotIn('Casual Heroes for adult gamers', source)
        self.assertNotIn('Built for adults who still game', source)
        self.assertNotIn('Aging, But Still Looting', source)
        self.assertNotIn('We live on Discord', source)

    def test_guest_action_wait_has_a_navigation_fallback(self):
        source = GUEST_HOME.read_text(encoding='utf-8')

        self.assertIn('Promise.all([', source)
        self.assertIn('window.setTimeout(continueToAction, 650)', source)

    def test_admin_dashboard_shows_onboarding_before_registration(self):
        admin_template = (
            Path(__file__).parent
            / 'admin_operations/templates/questlog_web/admin.html'
        ).read_text(encoding='utf-8')
        admin_view = (
            Path(__file__).parent / 'admin_operations/views_admin.py'
        ).read_text(encoding='utf-8')

        self.assertIn('Guest Onboarding', admin_template)
        self.assertIn('Game names are not stored in analytics', admin_template)
        self.assertIn("onboarding_game_selected: 'Picked a game'", admin_template)
        self.assertIn("'onboarding_funnel': {", admin_view)
        self.assertIn("utm_source='onboarding'", admin_view)
