import json
from pathlib import Path

from django.test import RequestFactory, SimpleTestCase
from django.urls import resolve

from app.elden_ring_reforged.data_paths import data_file
from app.questlog_web.soulslike_boss_catalog import find_supplemental_boss
from app.questlog_web.views_pages import api_sl_err_black_cradle_items
from app.questlog_web.soulslike_database_release import (
    _boss_detail_payload,
    _boss_combat_profiles,
    _boss_weapon_status_rows,
    _select_boss_phase,
)


DATA_PATH = data_file('err_builder_regulation_v2_3_5_2.json')
APP_ROOT = Path(__file__).resolve().parents[2]
AOW_PATH = (
    APP_ROOT
    / 'questlog_web/data/soulslike_aow_regulation.json'
)


class ErrBlackCradleTests(SimpleTestCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.regulation = json.loads(DATA_PATH.read_text(encoding='utf-8'))

    def test_black_cradle_weapons_have_exact_regulation_values(self):
        expected = {
            'Nox Ritual Dagger': (1220000, {'0': 56}, 4, 8, 28, 30),
            "Asimi's Brand": (3250000, {'0': 72, '3': 72}, 8.5, 12, 24, 30),
            'Black Moon Greatsword': (4130000, {'0': 91, '1': 91}, 17, 16, 20, 30),
        }
        for name, values in expected.items():
            with self.subTest(name=name):
                weapon = self.regulation['weapons'][name]['Standard']
                self.assertEqual(weapon['regulation_id'], values[0])
                self.assertEqual(weapon['attack'], values[1])
                self.assertEqual(weapon['weight'], values[2])
                self.assertEqual(weapon['requirements']['str'], values[3])
                self.assertEqual(weapon['requirements']['dex'], values[4])
                self.assertEqual(weapon['requirements']['arc'], values[5])
                self.assertEqual(weapon['max_upgrade'], 10)

    def test_black_cradle_talismans_are_description_only(self):
        for name in ('Tribal Keepsake', "Thread-Puller's Relic"):
            with self.subTest(name=name):
                talisman = self.regulation['talismans'][name]
                self.assertEqual(talisman['calculation_status'], 'description_only')
                self.assertEqual(talisman['modifiers'], {})

    def test_quest_item_api_returns_all_four_named_goods(self):
        response = api_sl_err_black_cradle_items(
            RequestFactory().get('/api/soulslike/err/items/')
        )
        payload = json.loads(response.content)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(payload['regulation_version'], '2.3.7.1')
        self.assertEqual(
            {item['name'] for item in payload['items']},
            {
                'Remembrance of the Sovereign Eternal',
                'Asimi, Silver Tear',
                "Asimi's Husk",
                'Asimi, Silver Chrysalid',
            },
        )
        self.assertEqual(
            resolve('/api/soulslike/err/items/').url_name,
            'api_sl_err_black_cradle_items',
        )

    def test_asimi_uses_the_resolved_static_combat_profile(self):
        boss = find_supplemental_boss(
            'elden_ring', 'err',
            'Asimi, Nascent Lord (The Black Cradle)',
        )

        self.assertEqual(boss['name'], 'Asimi, the Sovereign Eternal')
        self.assertEqual(
            boss['title'],
            'Asimi, Nascent Lord → The Sovereign Eternal',
        )
        self.assertIn(
            'Asimi, Sovereign Eternal', boss['search_aliases'],
        )
        self.assertEqual(
            boss['remembrance'], 'Remembrance of the Sovereign Eternal',
        )
        self.assertEqual(
            boss['location'], 'Eternal City of the Black Cradle',
        )
        self.assertNotIn('combat', boss)
        rows, coverage = _boss_combat_profiles('elden_ring', 'err', [boss])
        resolved = rows[0]
        self.assertTrue(resolved['combat_verified'])
        self.assertTrue(resolved['combat_profile_complete'])
        self.assertEqual(resolved['combat']['npc_param_id'], 75800060)
        self.assertEqual(resolved['combat']['hp'], 3000)
        self.assertEqual(resolved['combat']['encounter_effective_hp'], 6600)
        self.assertEqual(
            resolved['combat']['encounter_health_pool_model'],
            'single_persistent_pool',
        )
        self.assertEqual(
            sum(
                phase['effective_damage']
                for phase in resolved['combat']['phase_profiles'].values()
            ),
            36300,
        )
        self.assertEqual(resolved['combat']['stance'], 90)
        self.assertTrue(resolved['combat']['stance_verified'])
        self.assertEqual(
            resolved['combat']['identity']['phase_2_name_id'], 907580600,
        )
        self.assertEqual(
            resolved['combat']['title'],
            'Asimi, Nascent Lord → The Sovereign Eternal',
        )
        self.assertEqual(
            resolved['combat']['reward']['remembrance_goods_id'], 2965,
        )
        self.assertEqual(
            resolved['combat']['verification']['handoff_archive_sha256'],
            '2127fb6c758f17bfbd196a948e972e09e369d31403606a16e047a6c7fa55a506',
        )
        self.assertEqual(
            resolved['combat']['verification']['rejected_npc_param_id'],
            33209040,
        )
        self.assertEqual(
            resolved['combat']['post_defeat_grace']['name'],
            'Font of Blackest Night',
        )
        self.assertEqual(coverage['coverage'], 1)

    def test_asimi_status_matchup_applies_resident_scaling(self):
        boss = find_supplemental_boss(
            'elden_ring', 'err',
            'Asimi, Nascent Lord (The Black Cradle)',
        )
        rows, unused_coverage = _boss_combat_profiles(
            'elden_ring', 'err', [boss],
        )
        phase = _select_boss_phase(rows[0]['combat'], 'nascent_lord')
        statuses = _boss_weapon_status_rows({'frost': 100}, phase, game='err')

        self.assertEqual(statuses[0]['boss_threshold'], 810)
        self.assertEqual(statuses[0]['contacts_to_proc'], 9)

    def test_asimi_phases_keep_opposite_damage_lanes_separate(self):
        boss = find_supplemental_boss(
            'elden_ring', 'err',
            'Asimi, the Sovereign Eternal (Eternal City of the Black Cradle)',
        )
        rows, unused_coverage = _boss_combat_profiles(
            'elden_ring', 'err', [boss],
        )

        phase_one = _select_boss_phase(rows[0]['combat'], 'nascent_lord')
        phase_two = _select_boss_phase(rows[0]['combat'], 'sovereign_eternal')

        self.assertEqual(phase_one['stance'], 90)
        self.assertEqual(phase_one['phase_base_hp'], 3000)
        self.assertEqual(phase_one['phase_area_scaled_hp'], 16500)
        self.assertEqual(phase_one['area_scaling']['area_scaled_hp'], 16500)
        self.assertEqual(phase_one['conditional_regeneration_hp_per_tick'], 1650)
        self.assertEqual(phase_one['damage_negation']['slash'], -15)
        self.assertEqual(phase_one['damage_negation']['fire'], -15)
        self.assertEqual(phase_one['phase_effective_damage'], 6600)
        self.assertEqual(phase_one['conditional_regeneration_rate_percent'], 10)
        self.assertEqual(phase_two['stance'], 120)
        self.assertEqual(phase_two['phase_base_hp'], 5400)
        self.assertEqual(phase_two['phase_area_scaled_hp'], 29700)
        self.assertEqual(phase_two['area_scaling']['area_scaled_hp'], 29700)
        self.assertEqual(phase_two['conditional_regeneration_hp_per_tick'], 1485)
        self.assertEqual(phase_two['damage_negation']['pierce'], -15)
        self.assertEqual(phase_two['damage_negation']['lightning'], -15)
        self.assertEqual(phase_two['phase_effective_damage'], 29700)
        self.assertEqual(phase_two['conditional_regeneration_rate_percent'], 5)

    def test_asimi_boss_payload_switches_the_actual_matchup_phase(self):
        key = (
            'Asimi, the Sovereign Eternal '
            '(Eternal City of the Black Cradle)'
        )
        stats = {
            name: 40 for name in (
                'vigor', 'mind', 'endurance', 'strength', 'dexterity',
                'intelligence', 'faith', 'arcane',
            )
        }

        phase_one = _boss_detail_payload(
            'err', key, stats, weapon_scope='melee',
            encounter_phase='nascent_lord',
        )
        phase_two = _boss_detail_payload(
            'err', key, stats, weapon_scope='melee',
            encounter_phase='sovereign_eternal',
        )

        self.assertEqual(phase_one['encounter_phase'], 'nascent_lord')
        self.assertEqual(phase_one['best_damage_label'], 'Fire and Slash')
        self.assertEqual(phase_two['encounter_phase'], 'sovereign_eternal')
        self.assertEqual(phase_two['best_damage_label'], 'Lightning and Pierce')
        self.assertEqual(len(phase_two['phase_options']), 2)

    def test_asimi_phase_controls_are_visible_on_boss_page(self):
        template = (
            APP_ROOT
            / 'questlog_web/templates/questlog_web/soulslike_boss_detail.html'
        ).read_text(encoding='utf-8')
        self.assertIn('Verified multi-phase encounter', template)
        self.assertIn('name="phase"', template)
        self.assertIn('data-encounter-phase-choice', template)
        self.assertIn('questlog:boss-phase-scroll:', template)
        self.assertIn('form.action = window.location.pathname', template)
        self.assertNotIn('while event state', template)
        self.assertIn('When regenerating, this phase recovers', template)
        self.assertIn('boss.post_defeat_grace.name', template)

    def test_black_cradle_weapon_skill_rules_stay_locked(self):
        aow = json.loads(AOW_PATH.read_text(encoding='utf-8'))['games']['err']
        for name in ('Nox Ritual Dagger', "Asimi's Brand", 'Black Moon Greatsword'):
            with self.subTest(name=name):
                rule = aow['weapon_rules'][name]
                self.assertTrue(rule['disable_gem_attr'])
                self.assertFalse(rule['can_equip_standard_aow'])
                self.assertFalse(rule['can_equip_legendary_enkindled_aow'])
