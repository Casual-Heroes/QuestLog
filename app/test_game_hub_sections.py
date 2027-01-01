from types import SimpleNamespace
from unittest.mock import patch

from django.template.loader import get_template, render_to_string
from django.test import SimpleTestCase
from django.urls import resolve

from app.questlog_web.game_hub_sections import (
    ELDEN_VERSIONS, build_hub_sections, hub_journey, hub_journey_context,
    other_versions,
)

URLS = {'my_builds': '/mine/', 'guides': '/guides/', 'leaderboards': '/boards/'}


def build(features=(), urls=None):
    page = {'mode': 'err', 'features': features}
    sections = build_hub_sections(
        page, 'Elden Ring Reforged', '/builder/', '/db/', urls or URLS,
    )
    return {
        section['title']: {item['title']: item['url'] for item in section['items_list']}
        for section in sections
    }


class GameHubSectionTests(SimpleTestCase):
    def test_every_declared_feature_is_kept_in_its_group(self):
        groups = build((
            ('Build Planner', 'Plan', 'fa-x', 'builder'),
            ('Game Database', 'Browse', 'fa-x', 'database'),
            ('Find Players', 'Group', 'fa-x', 'lfg'),
            ('Special', 'Own link', 'fa-x', 'custom', '/special/'),
        ))
        self.assertEqual(groups['Play']['Build Planner'], '/builder/')
        self.assertEqual(groups['Play']['Special'], '/special/')
        self.assertEqual(groups['Look up']['Game Database'], '/db/')
        self.assertEqual(
            groups['With others']['Find Players'], '/lfg/?game=Elden%20Ring%20Reforged',
        )

    def test_a_feature_without_a_link_is_not_shown(self):
        self.assertNotIn('Soon', build((('Soon', '', 'fa-x', 'planned'),))['Play'])

    def test_game_specific_database_links_win(self):
        groups = build(urls={**URLS, 'bosses': '/db/boss/'})
        self.assertEqual(groups['Look up']['Bosses'], '/db/boss/')
        self.assertIn('category=weapons', groups['Look up']['Weapons'])

    def test_other_versions_link_to_real_pages(self):
        self.assertEqual(len(other_versions('err')), len(ELDEN_VERSIONS) - 1)
        self.assertEqual(other_versions('remnant_2'), [])
        for _key, _name, url in ELDEN_VERSIONS:
            resolve(url)

    def test_only_this_games_journey_is_shown(self):
        journeys = {'remnant_2': [{'name': 'Mine'}]}
        target = 'app.questlog_web.home_activity.load_member_journeys'
        with patch(target, side_effect=lambda _user, key: journeys.get(key, [])):
            self.assertIsNone(hub_journey(1, 'Elden Ring'))
            self.assertEqual(hub_journey(1, 'Remnant 2'), {'name': 'Mine'})
            self.assertIsNone(hub_journey(1, 'Unknown Game'))
            self.assertIsNone(hub_journey(None, 'Remnant 2'))

    def test_hubs_with_their_own_layout_show_the_members_journey(self):
        journey = {
            'name': 'Evercold Prep', 'game_label': 'Final Fantasy XIV',
            'deaths': 2, 'bosses_total': 0, 'current_goal': 'RDM 100',
            'url': '/soulslike/runs/mine/', 'cover_url': '/cover.webp',
        }
        card = render_to_string(
            'questlog_web/partials/hub_journey_card.html',
            {'journey': journey, 'game_name': 'Final Fantasy XIV'},
        )
        self.assertIn('/soulslike/runs/mine/', card)
        self.assertIn('2 deaths', card)
        self.assertNotIn('bosses', card)
        self.assertEqual(render_to_string(
            'questlog_web/partials/hub_journey_card.html', {'journey': None},
        ).strip(), '')
        for template in (
            'ffxiv.html', 'questlog_web/ffxiv_tools_hub.html',
            'questlog_web/survival_enshrouded.html',
            'questlog_web/soulslike_crimson_desert.html',
            'questlog_web/partials/dd2_game_landing.html',
            'questlog_web/soulslike_game_home.html',
        ):
            source = get_template(template).template.source
            self.assertIn('partials/hub_journey_card.html', source, template)

    def test_every_journey_game_offers_a_start_when_none_is_active(self):
        from app.questlog_web.home_activity import JOURNEY_START_KEYS
        from app.questlog_web.landing_context import build_landing_game_capabilities

        games = build_landing_game_capabilities()
        self.assertLessEqual(set(JOURNEY_START_KEYS), set(games))
        member = SimpleNamespace(id=1)
        with patch(
            'app.questlog_web.home_activity.load_member_journeys', return_value=[],
        ), patch('questlog_ffxiv_journeys.workspace.allowed', return_value=False):
            for key, start in JOURNEY_START_KEYS.items():
                name = games[key]['name']
                url = hub_journey_context(member, name)['hub_journey_start']
                expected = '' if key == 'ffxiv' else f'/soulslike/runs/?game={start}#start-journey'
                self.assertEqual(url, expected, name)
            self.assertEqual(
                hub_journey_context(None, 'Remnant II')['hub_journey_start'], '',
            )
            self.assertEqual(
                hub_journey_context(member, 'Helldivers 2')['hub_journey_start'], '',
            )
        card = render_to_string('questlog_web/partials/hub_journey_card.html', {
            'journey': None, 'start_url': '/start/', 'game_name': 'Remnant II',
        })
        self.assertIn('href="/start/"', card)

    def test_builder_game_menu_is_not_clipped_by_its_banner(self):
        theme = get_template('questlog_web/partials/theme.html').template.source
        self.assertIn(
            ':has(.absolute.top-full, [id$="game-menu"]) { overflow:visible;', theme,
        )
        self.assertIn(':is(.fas,.far,.fab,.fa).hidden', theme)
