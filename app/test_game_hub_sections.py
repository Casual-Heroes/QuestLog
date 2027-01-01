from unittest.mock import patch

from django.test import SimpleTestCase
from django.urls import resolve

from app.questlog_web.game_hub_sections import (
    ELDEN_VERSIONS, build_hub_sections, hub_journey, other_versions,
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
