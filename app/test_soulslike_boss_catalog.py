import json

from django.test import SimpleTestCase

from app.questlog_web.soulslike_boss_catalog import (
    find_supplemental_boss,
    supplemental_bosses,
)
from app.questlog_web.soulslike_database_release import (
    _SOULSLIKE_BOSS_COMBAT_PATH,
    _SOULSLIKE_BOSS_REGULATION_VERSIONS,
    _VANILLA_BUILDER_REGULATION_PATH,
)


class SupplementalBossCatalogTests(SimpleTestCase):

    def test_elden_ring_boss_release_matches_checked_in_exports(self):
        with _VANILLA_BUILDER_REGULATION_PATH.open(encoding='utf-8') as source:
            builder_release = json.load(source)['regulation_version']
        with _SOULSLIKE_BOSS_COMBAT_PATH.open(encoding='utf-8') as source:
            boss_data = json.load(source)['games']['elden_ring']
            boss_release = boss_data['regulation_version']
        self.assertEqual(
            _SOULSLIKE_BOSS_REGULATION_VERSIONS['elden_ring'],
            builder_release,
        )
        self.assertEqual(builder_release, boss_release)

    def test_elden_ring_export_profiles_are_not_hidden_by_release_guard(self):
        from app.questlog_web.soulslike_database_release import (
            _boss_combat_profiles,
        )

        with _SOULSLIKE_BOSS_COMBAT_PATH.open(encoding='utf-8') as source:
            profiles = json.load(source)['games']['elden_ring']['bosses']
        boss_key, profile = next(iter(profiles.items()))
        bosses, coverage = _boss_combat_profiles('elden_ring', 'vanilla', [{
            'key': boss_key,
            'name': profile.get('name') or boss_key,
            'location': '',
            'region': '',
            'tier': '',
        }])

        self.assertTrue(bosses[0]['combat_verified'])
        self.assertEqual(coverage['coverage'], 1)
        self.assertEqual(coverage['regulation_version'], '1.17')

    def test_err_catalog_contains_caelid_alabaster_lord(self):
        bosses = supplemental_bosses('elden_ring', 'err')

        self.assertIn({
            'key': 'Alabaster Lord (East of the Church of the Plague)',
            'name': 'Alabaster Lord',
            'location': 'East of the Church of the Plague',
            'region': 'Caelid',
            'tier': 'great_enemy',
        }, bosses)

    def test_err_catalog_keeps_war_dead_leonine_separate(self):
        bosses = supplemental_bosses('elden_ring', 'err')

        self.assertIn({
            'key': 'Leonine Misbegotten (War-Dead Catacombs)',
            'name': 'Leonine Misbegotten',
            'location': 'War-Dead Catacombs',
            'region': 'Caelid',
            'tier': 'great_enemy',
        }, bosses)
        self.assertNotIn(
            'Leonine Misbegotten (Castle Morne)',
            {boss['key'] for boss in bosses},
        )

    def test_legacy_err_game_name_is_normalized(self):
        boss = find_supplemental_boss(
            'err',
            'vanilla',
            'Alabaster Lord (East of the Church of the Plague)',
        )

        self.assertIsNotNone(boss)
        self.assertEqual(boss['region'], 'Caelid')

    def test_vanilla_catalog_is_unchanged(self):
        self.assertEqual(supplemental_bosses('elden_ring', 'vanilla'), [])

    def test_callers_cannot_mutate_the_shared_catalog(self):
        bosses = supplemental_bosses('elden_ring', 'err')
        bosses[0]['name'] = 'Changed'

        fresh = supplemental_bosses('elden_ring', 'err')
        self.assertEqual(fresh[0]['name'], 'Alabaster Lord')
