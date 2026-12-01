import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from django.test import SimpleTestCase

from app.questlog_web.soulslike_database_release import (
    _boss_map_url,
    _select_boss_phase,
    _soulslike_boss_combat,
)
from app.questlog_web.er_err_regulation_release import (
    boss_missing_v2_receipt,
    boss_missing_v2_release,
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

    def test_complete_missing_v2_release_is_promoted(self):
        receipt = boss_missing_v2_receipt()
        release = boss_missing_v2_release()
        self.assertTrue(receipt['complete'])
        self.assertEqual(receipt['active_final_hp_records'], 485)
        self.assertEqual(receipt['catalog_tombstones'], 3)
        self.assertEqual(receipt['unresolved'], 0)
        self.assertEqual(len(release['final_encounter_hp.json']), 485)
        self.assertEqual(len(release['phase_combat_profiles.json']), 14)
        self.assertEqual(release['unresolved.json'], [])

        elden_beast_source = next(
            row for row in release['final_encounter_hp.json']
            if row['game'] == 'err'
            and row['boss_key'] == 'Elden Beast (Elden Throne)'
        )
        component = elden_beast_source['components'][0]
        self.assertEqual(
            [row['row_id'] for row in component['resident_hp_effects']],
            [7170],
        )
        self.assertEqual(component['event_hp_effects'], [])
        self.assertEqual(
            {row['row_id'] for row in component[
                'conditional_event_hp_effects'
            ]},
            {
                7200, 3005000, 7000950, 7000970, 7000971,
                7000972, 7000973, 7000974, 7000975, 7000976,
            },
        )

        err = self.combat['games']['err']['bosses']
        beast = err['Elden Beast (Elden Throne)']
        self.assertEqual(beast['base_npc_hp'], 4001)
        self.assertEqual(beast['encounter_effective_hp'], 20005)
        self.assertEqual(
            beast['encounter_hp_verification']['formula'],
            'trunc(4001 * 5.0)',
        )

        self.assertEqual(
            err['Dryleaf Dane (Scadu Altus)']['player_style_source'][
                'chara_init_id'
            ],
            2024251,
        )
        acacio = err["Thief-Taker Acacio (Malefactor's Evergaol)"]
        self.assertEqual(acacio['npc_param_id'], 39100120)
        self.assertEqual(
            acacio['player_style_source']['chara_init_id'], 23561,
        )
        self.assertEqual(acacio['encounter_effective_hp'], 8536)
        azash = err['Azash, Pride of the Redmanes (Redmane Castle)']
        self.assertEqual(azash['profile_type'], 'npc')
        self.assertEqual(azash['npc_param_id'], 42702041)
        self.assertNotIn('player_style_source', azash)

        for key in (
            "Mimic Tear (Night's Sacred Ground)",
            'Stray Mimic Tear (Hidden Path to the Haligtree)',
        ):
            self.assertEqual(err[key]['stance'], 999)

        self.assertNotIn(
            'Crystalians (Duo) (Sellia Crystal Tunnel)', err,
        )
        self.assertNotIn(
            'Mohg, the Omen (Leyndell, Royal Capital)', err,
        )
        self.assertNotIn(
            'Astel, Stars of Darkness (Yelough Anix Tunnel)', err,
        )
        self.assertIn('Gaping Jaw (Yelough Anix Tunnel)', err)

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

    def test_err_maliketh_status_thresholds_stay_phase_specific(self):
        key = 'Maliketh, the Black Blade (Crumbling Farum Azula)'
        boss = self.combat['games']['err']['bosses'][key]
        phase_one = _select_boss_phase(boss, 'phase_1')
        phase_two = _select_boss_phase(boss, 'phase_2')

        self.assertEqual(
            phase_one['status_resistance']['bleed']['base_threshold'], 450,
        )
        self.assertEqual(
            phase_one['status_resistance']['death_blight']['base_threshold'],
            999,
        )
        self.assertEqual(
            phase_two['status_resistance']['death_blight']['base_threshold'],
            360,
        )
        self.assertEqual(
            phase_two['status_resistance']['bleed']['base_threshold'], 540,
        )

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
