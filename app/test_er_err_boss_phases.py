import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from django.test import SimpleTestCase

from app.questlog_web.soulslike_database_release import (
    _boss_map_url,
    _select_boss_phase,
    _soulslike_boss_combat,
)


PHASE_DATA_PATH = (
    Path(__file__).parent
    / 'questlog_web/data/soulslike_boss_phases_v1.json'
)


class ErErrBossPhaseReleaseTests(SimpleTestCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.release = json.loads(PHASE_DATA_PATH.read_text(encoding='utf-8'))
        cls.combat = _soulslike_boss_combat()

    def test_release_is_complete_and_version_separated(self):
        self.assertEqual(
            self.release['schema'], 'questlog.soulslike.boss_phases.v1',
        )
        expected = {
            'elden_ring': ('1.17.1', 236, 68, 11),
            'err': ('2.3.5.0', 252, 70, 12),
        }
        for game, (version, catalog, linked, selectable) in expected.items():
            with self.subTest(game=game):
                release = self.release['games'][game]
                self.assertEqual(release['game_version'], version)
                self.assertEqual(release['catalog_bosses'], catalog)
                self.assertEqual(release['event_linked_bosses'], linked)
                self.assertEqual(len(release['bosses']), linked)
                self.assertEqual(sum(
                    row['phase_presentation'] == 'selectable_phase_cards'
                    for row in release['bosses'].values()
                ), selectable)

    def test_public_release_omits_raw_event_and_filesystem_details(self):
        banned_keys = {
            'event_id', 'entity_id', 'map_id', 'source_file',
            'source_path', 'instruction', 'instructions',
        }

        def inspect(value):
            if isinstance(value, dict):
                self.assertTrue(banned_keys.isdisjoint(value))
                for child in value.values():
                    inspect(child)
            elif isinstance(value, list):
                for child in value:
                    inspect(child)
            elif isinstance(value, str):
                self.assertNotIn('/home/', value)
                self.assertNotIn('\\Users\\', value)

        inspect(self.release)

    def test_selectable_profiles_are_resolved_without_cross_game_values(self):
        for game, game_release in self.release['games'].items():
            for key, row in game_release['bosses'].items():
                if row['phase_presentation'] != 'selectable_phase_cards':
                    continue
                with self.subTest(game=game, boss=key):
                    profiles = row.get('phase_profiles')
                    if game == 'err' and key.startswith('Asimi,'):
                        profiles = self.combat['games'][game]['bosses'][key][
                            'phase_profiles'
                        ]
                    self.assertEqual(len(profiles), len(row['phase_sequence']))
                    for phase in profiles.values():
                        self.assertGreater(phase['base_hp'], 0)
                        self.assertGreater(phase['area_scaled_hp'], 0)

        key = 'Fire Giant (Mountaintops of the Giants)'
        er = self.combat['games']['elden_ring']['bosses'][key]
        err = self.combat['games']['err']['bosses'][key]
        self.assertNotEqual(
            er['phase_profiles']['phase_1']['area_scaled_hp'],
            err['phase_profiles']['phase_1']['area_scaled_hp'],
        )

    def test_shared_health_bar_keeps_hp_but_changes_combat_profile(self):
        key = 'Hoarah Loux / Godfrey (Leyndell, Ashen Capital)'
        boss = self.combat['games']['err']['bosses'][key]
        phase_one = _select_boss_phase(boss, 'phase_1')
        phase_two = _select_boss_phase(boss, 'phase_2')

        self.assertEqual(boss['phase_health_model'], 'shared_health_pool')
        self.assertEqual(phase_one['phase_area_scaled_hp'], 15764)
        self.assertEqual(phase_two['phase_area_scaled_hp'], 15764)
        self.assertEqual(phase_one['stance'], 110)
        self.assertEqual(phase_two['stance'], 105)
        self.assertEqual(phase_one['damage_negation']['holy'], 25)
        self.assertEqual(phase_two['damage_negation']['holy'], 10)

    def test_mapped_boss_link_filters_map_to_that_boss(self):
        key = 'Margit, the Fell Omen (Stormveil Castle Gate)'
        boss = self.combat['games']['elden_ring']['bosses'][key]
        map_url = _boss_map_url('elden_ring', key, boss)
        query = parse_qs(urlparse(map_url).query)

        self.assertIn('/elden-ring/map/', map_url)
        self.assertEqual(query['q'], ['Margit, the Fell Omen'])
        self.assertEqual(query['kinds'], ['boss'])

    def test_separate_phase_pools_and_unbreakable_stance_are_preserved(self):
        key = 'Rennala, Queen of the Full Moon (Raya Lucaria Academy)'
        boss = self.combat['games']['elden_ring']['bosses'][key]
        phase_one = _select_boss_phase(boss, 'phase_1')
        phase_two = _select_boss_phase(boss, 'phase_2')

        self.assertEqual(boss['phase_health_model'], 'separate_phase_pools')
        self.assertEqual(phase_one['phase_area_scaled_hp'], 3493)
        self.assertEqual(phase_two['phase_area_scaled_hp'], 4097)
        self.assertLess(phase_one['stance'], 0)
        self.assertEqual(phase_two['stance'], 80)

    def test_asimi_keeps_its_independently_verified_phase_rows(self):
        key = (
            'Asimi, the Sovereign Eternal '
            '(Eternal City of the Black Cradle)'
        )
        boss = self.combat['games']['err']['bosses'][key]
        phase_one = _select_boss_phase(boss, 'nascent_lord')
        phase_two = _select_boss_phase(boss, 'sovereign_eternal')

        self.assertEqual(boss['phase_health_model'], 'discarded_remainder')
        self.assertEqual(phase_one['phase_area_scaled_hp'], 16500)
        self.assertEqual(phase_two['phase_area_scaled_hp'], 29700)
        self.assertEqual(phase_one['conditional_regeneration_hp_per_tick'], 1650)
        self.assertEqual(phase_two['conditional_regeneration_hp_per_tick'], 1485)
