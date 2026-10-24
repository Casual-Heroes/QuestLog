import json
from pathlib import Path

from django.test import RequestFactory, SimpleTestCase
from django.urls import resolve, reverse

from app.elden_ring_reforged.difficulty import (
    CONTRACT_SHA256,
    DIFFICULTY_MODES_SHA256,
    api_sl_err_difficulty_challenges,
    err_difficulty_challenge_contract,
)


APP_ROOT = Path(__file__).resolve().parents[2]
DATABASE_VIEW = APP_ROOT / 'questlog_web/soulslike_database_release.py'
DATABASE_TEMPLATE = (
    APP_ROOT / 'questlog_web/templates/questlog_web/soulslike_database.html'
)


class ErrDifficultyChallengeTests(SimpleTestCase):
    def test_contract_has_every_verified_mode_and_challenge(self):
        contract = err_difficulty_challenge_contract()
        modes = {
            row['key']: row for row in contract['difficulty_modes']
        }

        self.assertEqual(contract['game_version'], '2.3.5.3')
        self.assertEqual(contract['difficulty_version'], '2.3.5.x')
        self.assertEqual(len(modes), 7)
        self.assertEqual(
            {key: row['status_buildup_received'] for key, row in modes.items()},
            {
                'relaxed': 0.75, 'casual': 0.8, 'normal': 0.9,
                'reforged': 1, 'adept': 1.05, 'hard': 1.1,
                'master': 1.15,
            },
        )
        self.assertTrue(all(
            len(row['enemy_damage']) == 5
            for row in modes.values()
        ))
        self.assertEqual(
            {key: row['enemy_hp'] for key, row in modes.items()},
            {
                'relaxed': 0.35, 'casual': 0.6, 'normal': 0.8,
                'reforged': 1, 'adept': 1.35, 'hard': 1.6,
                'master': 2,
            },
        )
        self.assertEqual(modes['relaxed']['enemy_damage_multiplier'], None)
        self.assertEqual(
            {row['key']: row['multiplier'] for row in modes['relaxed']['enemy_damage']},
            {
                'physical': 0.35, 'magic': 0.35, 'fire': 0.35,
                'lightning': 0.5, 'holy': 0.35,
            },
        )
        self.assertEqual(modes['hard']['behavior_route'], 'hard')
        self.assertEqual(modes['master']['behavior_route'], 'hard')
        self.assertTrue(modes['reforged']['is_baseline'])
        self.assertEqual(len(contract['challenges']), 4)
        forced_combat = next(
            row for row in contract['challenges']
            if row['key'] == 'forced_combat'
        )
        self.assertEqual(
            forced_combat['summary'],
            'You cannot use most world interactions until combat ends.',
        )
        turbo = next(
            row for row in contract['challenges']
            if row['key'] == 'turbo_mode'
        )
        self.assertIn('1.20× action speed', turbo['calculation_effect'])
        self.assertIn('+30 stamina recovery', turbo['calculation_effect'])

    def test_enemy_scaling_is_separate_and_complete(self):
        scaling = err_difficulty_challenge_contract()['enemy_scaling']
        base = scaling['base_game']
        shadow = scaling['shadow_realm']

        self.assertFalse(scaling['selectable_toggle'])
        self.assertEqual([row['level'] for row in base], list(range(0, 181, 9)))
        self.assertEqual([row['level'] for row in shadow], list(range(21)))
        self.assertEqual(base[0]['hp'], 1)
        self.assertEqual(base[-1]['hp'], 5.5)
        self.assertEqual(base[-1]['physical_attack'], 3.3)
        self.assertEqual(base[-1]['holy_attack'], 3.3)
        self.assertEqual(base[-1]['physical_defense'], 5)
        self.assertEqual(base[-1]['holy_defense'], 5)
        self.assertEqual(base[-1]['blood_resistance'], 1.5)
        self.assertEqual(base[-1]['sleep_resistance'], 1.5)
        for row in base:
            self.assertEqual(
                {row[f'{lane}_attack'] for lane in (
                    'physical', 'magic', 'fire', 'lightning', 'holy',
                )},
                {row['physical_attack']},
            )
            self.assertEqual(
                {row[f'{lane}_defense'] for lane in (
                    'physical', 'magic', 'fire', 'lightning', 'holy',
                )},
                {row['physical_defense']},
            )
        self.assertTrue(scaling['shadow_direct_profiles_identical'])
        self.assertTrue(scaling['shadow_linked_profiles_complete'])
        self.assertEqual(shadow[0]['blessing_hp'], 1)
        self.assertEqual(shadow[0]['blessing_attack'], 1)
        self.assertEqual(shadow[-1]['blessing_hp'], 1.5)
        self.assertEqual(shadow[-1]['blessing_attack'], 1.5)
        self.assertEqual(shadow[-1]['combined_hp'], 8.25)
        self.assertEqual(shadow[-1]['combined_attack'], 4.95)
        self.assertIn('Character level alone does not select', scaling['selection_note'])

    def test_public_contract_does_not_expose_engine_routing(self):
        contract = err_difficulty_challenge_contract()
        serialized = json.dumps(contract, sort_keys=True)

        self.assertEqual(contract['provenance']['contract_sha256'], CONTRACT_SHA256)
        self.assertEqual(
            contract['provenance']['difficulty_modes_sha256'],
            DIFFICULTY_MODES_SHA256,
        )
        for internal_value in (
            '1049632512', '1049630551', '150098', '161601', '30255',
            'SpEffectParam.param', 'common.emevd',
        ):
            self.assertNotIn(internal_value, serialized)
        for row in contract['difficulty_modes']:
            self.assertIn('enemy_hp', row)
            self.assertIn('enemy_damage', row)
            self.assertNotIn('selection_flag', row)
            self.assertNotIn('enemy_effect_id', row)

    def test_public_api_and_database_category_are_registered(self):
        path = '/api/soulslike/err/difficulty-challenges/'
        match = resolve(path)
        self.assertEqual(match.url_name, 'api_sl_err_difficulty_challenges')
        self.assertEqual(reverse(match.url_name), path)

        response = api_sl_err_difficulty_challenges(
            RequestFactory().get(path)
        )
        payload = json.loads(response.content)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(payload['difficulty_modes']), 7)
        self.assertEqual(len(payload['enemy_scaling']['base_game']), 21)

        view_source = DATABASE_VIEW.read_text(encoding='utf-8')
        template = DATABASE_TEMPLATE.read_text(encoding='utf-8')
        self.assertIn("('difficulty', 'Difficulty & Challenges')", view_source)
        self.assertIn("database_category == 'difficulty'", template)
        self.assertIn('Every non-baseline difficulty changes enemy combat statistics', template)
        self.assertIn('Relaxed Mode does not use one universal damage value', template)
        self.assertIn("database_category != 'difficulty'", template)
