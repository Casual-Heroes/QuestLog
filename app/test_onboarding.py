from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.http import HttpResponse
from django.test import RequestFactory
from django.template.loader import render_to_string
from django.test import SimpleTestCase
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


class GuestOnboardingTests(SimpleTestCase):
    def test_signed_in_member_can_explicitly_open_public_landing_page(self):
        request = RequestFactory().get(
            '/', HTTP_HOST='questlog.casual-heroes.com',
        )
        member = SimpleNamespace(id=42, username='member')
        with patch(
            'app.questlog_web.helpers.get_web_user', return_value=member,
        ), patch(
            'app.questlog_web.landing_context.build_public_landing_context',
            return_value={'landing_stats': {}},
        ), patch(
            'app.views.render', return_value=HttpResponse('landing'),
        ) as mocked_render:
            response = views.home(request)

        self.assertEqual(response.status_code, 200)
        mocked_render.assert_called_once_with(
            request,
            'questlog_web/landing.html',
            {
                'web_user': member,
                'active_page': 'home',
                'landing_stats': {},
            },
        )

    def test_onboarding_interaction_route_is_registered(self):
        match = resolve('/api/onboarding/interaction/')
        self.assertEqual(match.url_name, 'questlog_web_api_onboarding_interaction')

    def test_guest_home_starts_with_game_and_real_intentions(self):
        source = GUEST_HOME.read_text(encoding='utf-8')

        self.assertIn('What are you playing?', source)
        self.assertIn('Make a Build', source)
        self.assertIn('Track a Run', source)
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

    def test_quick_game_choices_are_specific_and_find_players_opens_people(self):
        guest_source = GUEST_HOME.read_text(encoding='utf-8')
        member_source = MEMBER_HOME.read_text(encoding='utf-8')

        for template_name, source in (
            ('guest', guest_source),
            ('member', member_source),
        ):
            with self.subTest(template=template_name):
                self.assertIn('Palworld', source)
                self.assertIn('1623730', source)
                self.assertIn(
                    "{% url \"questlog_web_gamers\" %}?game=' + encodedGame + '#by-game'",
                    source,
                )
                self.assertGreaterEqual(
                    source.count(
                        "{% url \"questlog_web_gamers\" %}?game=' + encodedGame + '#by-game'"
                    ),
                    4,
                )

        self.assertNotIn('data-guest-game="Survival Games"', guest_source)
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
        self.assertIn('/api/onboarding/interaction/', html)
        self.assertNotIn('Casual Heroes for adult gamers', html)

    def test_public_onboarding_uses_questlog_identity(self):
        source = GUEST_HOME.read_text(encoding='utf-8')

        self.assertIn('Your games. Your builds.', source)
        self.assertIn('Your people. One QuestLog.', source)
        self.assertIn(
            'Keep your games, builds, and progress in one place.',
            source,
        )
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
            / 'questlog_web/templates/questlog_web/admin.html'
        ).read_text(encoding='utf-8')
        admin_view = (
            Path(__file__).parent / 'questlog_web/views_admin.py'
        ).read_text(encoding='utf-8')

        self.assertIn('Guest Onboarding', admin_template)
        self.assertIn('Game names are not stored in analytics', admin_template)
        self.assertIn("onboarding_game_selected: 'Picked a game'", admin_template)
        self.assertIn("'onboarding_funnel': {", admin_view)
        self.assertIn("utm_source='onboarding'", admin_view)
