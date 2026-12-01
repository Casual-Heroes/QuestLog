import json
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase

from app.questlog_web.views_pages import (
    _builder_name_key,
    _soulslike_aow_regulation,
    api_sl_aow,
    api_sl_err_aow_skills,
    api_sl_err_enkindling,
    api_sl_err_enkindling_eligible,
)
from app.questlog_web.er_err_regulation_release import VERSIONS, category_payload


class _Result:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None


class _AowDb:
    def execute(self, statement, params=None):
        sql = str(statement)
        if "__GENERAL_CHANGES__" in sql and "name !=" not in sql:
            return _Result([])
        if "sl_err_aow_skills" in sql:
            return _Result([(
                'Cragblade', 'Melee Armaments - No Whips', 'Gravitational',
                'Pulls a rocky weapon from the ground and raises attack power.',
                '', '', False, False, '',
            )])
        return _Result([(
            1, 'Cragblade', 'heavy', 16, 'all melee weapons', '',
            'Bury the armament in the ground, pulling rocks onto its surface.',
        )])


class SoulslikeAowRegulationTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_enkindling_damage_proc_contract_matches_regulation_chains(self):
        path = (
            Path(__file__).parent
            / 'elden_ring_reforged/data/'
            / 'err_enkindling_damage_procs_v2_3_7_1.json'
        )
        contract = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual(contract['regulation_version'], '2.3.7.1')
        self.assertEqual(len(contract['resolved_bonus_damage_procs']), 9)
        self.assertFalse(
            contract['calculation_contract']['raw_attack_power_is_sheet_ar']
        )
        categories = {
            name: {
                int(row['id']): row['fields']
                for row in category_payload('err', name)['rows']
            }
            for name in ('sp_effect', 'behavior_pc', 'bullet', 'atk_pc')
        }
        for proc in contract['resolved_bonus_damage_procs']:
            evidence = proc['evidence']
            self.assertEqual(
                categories['sp_effect'][
                    evidence['sp_effect_param_id']
                ]['behaviorId'],
                evidence['behavior_param_pc_id'],
            )
            self.assertEqual(
                categories['behavior_pc'][
                    evidence['behavior_param_pc_id']
                ]['refId'],
                evidence['bullet_param_id'],
            )
            self.assertEqual(
                categories['bullet'][evidence['bullet_param_id']][
                    'atkId_Bullet'
                ],
                evidence['atk_param_pc_id'],
            )
            self.assertEqual(
                categories['atk_pc'][evidence['atk_param_pc_id']][
                    evidence['atk_param_field']
                ],
                proc['raw_attack_power'],
            )
            self.assertFalse(proc['sheet_ar_inclusion'])

        unresolved = contract['unresolved_bonus_damage_procs']
        self.assertEqual(
            {(row['affix'], row['star']) for row in unresolved},
            {('Twinbird', 3), ('Decaying', 3)},
        )
        self.assertTrue(all(not row['sheet_ar_inclusion'] for row in unresolved))

    def test_cragblade_exactly_excludes_whips_in_both_games(self):
        catalog = _soulslike_aow_regulation()['games']
        for game in ('elden_ring', 'err'):
            compatible = catalog[game]['ashes']['Cragblade'][
                'compatible_weapon_types'
            ]
            self.assertIn('Straight Sword', compatible)
            self.assertIn('Katana', compatible)
            self.assertNotIn('Whip', compatible)
        self.assertEqual(
            catalog['elden_ring']['ashes']['Cragblade']['affinity'],
            'Heavy',
        )
        self.assertEqual(
            catalog['err']['ashes']['Cragblade']['affinity'],
            'Gravitational',
        )
        self.assertTrue(
            catalog['err']['weapon_rules']['Meteoric Ore Blade'][
                'can_equip_legendary_enkindled_aow'
            ]
        )
        self.assertFalse(
            catalog['elden_ring']['weapon_rules']['Meteoric Ore Blade'][
                'can_equip_legendary_enkindled_aow'
            ]
        )

    def test_err_2322_decodes_dlc_weapon_category_bitfields(self):
        err = _soulslike_aow_regulation()['games']['err']
        self.assertEqual(err['regulation_version'], VERSIONS['err'])
        ashes = err['ashes']
        self.assertEqual(
            ashes['Piercing Throw']['compatible_weapon_types'],
            ['Throwing Blade'],
        )
        self.assertEqual(
            ashes['Rolling Sparks']['compatible_weapon_types'],
            ['Perfume Bottle'],
        )
        self.assertEqual(
            ashes['Blind Spot']['compatible_weapon_types'],
            ['Backhand Blade'],
        )
        self.assertIn(
            'Great Katana',
            ashes['Overhead Stance']['compatible_weapon_types'],
        )

    def test_err_2352_parry_and_earthshaker_rows_are_active(self):
        ashes = _soulslike_aow_regulation()['games']['err']['ashes']
        self.assertIn(
            'Backhand Blade', ashes['Parry']['compatible_weapon_types'],
        )
        self.assertEqual(
            ashes["Hoarah Loux's Earthshaker"]['fp_costs'],
            [
                {'cost': 300, 'input': 'L2'},
                {'cost': 300, 'input': 'R2 follow-up'},
            ],
        )

    def test_err_unnamed_regulation_weapon_aliases_have_exact_aow_rules(self):
        rules = _soulslike_aow_regulation()['games']['err']['weapon_rules']
        for name in (
            "Ambassador's Cudgel",
            'Gracebound Katana',
            'Rotten Crystal Ringblade',
            'Vulgar Militia Chain Sickle',
        ):
            self.assertIn(name, rules)
            self.assertGreater(rules[name]['regulation_id'], 0)

    def test_every_err_builder_weapon_has_regulation_aow_rules(self):
        catalog = _soulslike_aow_regulation()['games']['err']
        builder_path = (
            Path(__file__).parent
            / 'elden_ring_reforged/data/err_builder_regulation_v2_3_5_2.json'
        )
        builder_weapons = json.loads(
            builder_path.read_text(encoding='utf-8')
        )['weapons']
        normalized_rules = {_builder_name_key(name) for name in catalog['weapon_rules']}
        missing = [
            name for name in builder_weapons
            if _builder_name_key(name) not in normalized_rules
        ]
        self.assertEqual(missing, [])

    def test_starscourge_native_skill_comes_from_exact_regulation_link(self):
        rule = _soulslike_aow_regulation()['games']['err'][
            'weapon_rules'
        ]['Starscourge Greatswords']
        self.assertEqual(rule['regulation_id'], 4050000)
        self.assertTrue(rule['disable_gem_attr'])
        self.assertFalse(rule['can_equip_standard_aow'])
        self.assertTrue(rule['can_equip_legendary_enkindled_aow'])
        self.assertEqual(rule['native_skill']['sword_arts_id'], 1032)
        self.assertEqual(rule['native_skill']['name'], 'Starcaller Cry')
        self.assertEqual(rule['native_skill']['fp_cost'], 180)

    def test_plus_25_weapon_is_not_treated_as_somber(self):
        rule = _soulslike_aow_regulation()['games']['err'][
            'weapon_rules'
        ]["Demi-Human Queen's Staff"]
        self.assertEqual(rule['max_upgrade'], 25)
        self.assertFalse(rule['is_somber_upgrade'])
        self.assertTrue(rule['disable_gem_attr'])
        self.assertTrue(rule['can_equip_standard_aow'])
        self.assertFalse(rule['can_equip_legendary_enkindled_aow'])

        all_rules = _soulslike_aow_regulation()['games']['err']['weapon_rules']
        wrongly_eligible = [
            name for name, values in all_rules.items()
            if values['can_equip_legendary_enkindled_aow']
            and values.get('max_upgrade') != 10
        ]
        self.assertEqual(wrongly_eligible, [])

    def test_err_enkindling_catalog_is_the_complete_exact_regulation_set(self):
        ashes = _soulslike_aow_regulation()['games']['err']['ashes']
        variants = [
            variant
            for ash in ashes.values()
            for variant in ash['enkindling_variants']
        ]
        self.assertEqual(len(variants), 1710)
        self.assertEqual(
            {rarity: sum(v['rarity'] == rarity for v in variants)
             for rarity in ('common', 'rare', 'legendary')},
            {'common': 570, 'rare': 570, 'legendary': 570},
        )
        self.assertEqual(len({variant['affix'] for variant in variants}), 39)
        self.assertTrue(all(variant['regulation_id'] for variant in variants))
        self.assertTrue(all(variant['sp_effect_ids'] for variant in variants))
        self.assertTrue(all(
            variant['compatible_weapon_types'] for variant in variants
        ))

    def test_enkindling_api_uses_current_sheet_and_context_contracts(self):
        class EnkindlingDb:
            def execute(self, statement, params=None):
                sql = str(statement)
                if "sl_err_enkindling_system" in sql:
                    return _Result([])
                return _Result([
                    (
                        'Sovereign', 'Heavy',
                        '+4 Poise, x1.025 Equip Load',
                        'Successful skill hits grant faster recovery',
                        'x1.05 Attack Power of Redmane skills',
                        '{"type":"poise_and_equip_load","poise":4,"equip_load_mult":1.025}',
                        None, None,
                    ),
                    (
                        'Sanguine', 'Blood',
                        '+1 Faith, +1 Arcane',
                        'Weapon hits deal bonus Fire Damage',
                        'Status Bleed from skills deals x1.15 damage',
                        None, None, None,
                    ),
                ])

        @contextmanager
        def fake_session():
            yield EnkindlingDb()

        request = self.factory.get('/api/soulslike/err/enkindling/')
        with patch(
            'app.questlog_web.views_pages.get_db_session',
            side_effect=fake_session,
        ):
            payload = json.loads(api_sl_err_enkindling(request).content)

        sovereign = payload['affixes'][0]
        self.assertEqual(sovereign['tiers'][0]['text'], '+4 Poise, x1.01 Equip Load')
        self.assertEqual(
            sovereign['tiers'][0]['static_effect']['equip_load_mult'], 1.01
        )
        self.assertEqual(
            sovereign['tiers'][2]['context_effect'],
            {
                'type': 'skill_family_damage_mult',
                'skill_family': 'Redmane',
                'damage_type': 'all',
                'value': 1.05,
                'source_sp_effect_id': 2010070,
            },
        )
        sanguine = next(
            affix for affix in payload['affixes']
            if affix['name'] == 'Sanguine'
        )
        self.assertEqual(
            sanguine['tiers'][1]['damage_proc']['raw_attack_power'], 18
        )
        self.assertEqual(
            sanguine['tiers'][1]['damage_proc']['evidence'][
                'sp_effect_param_id'
            ],
            2001140,
        )

    def test_eligible_endpoint_returns_exact_variant_rows(self):
        class EnkindlingDb:
            def execute(self, statement, params=None):
                return _Result([])

        @contextmanager
        def fake_session():
            yield EnkindlingDb()

        request = self.factory.get(
            '/api/soulslike/err/enkindling/eligible/',
            {'aow': 'Cragblade'},
        )
        with patch(
            'app.questlog_web.views_pages.get_db_session',
            side_effect=fake_session,
        ):
            payload = json.loads(
                api_sl_err_enkindling_eligible(request).content
            )

        self.assertTrue(payload['regulation_verified'])
        self.assertEqual(payload['eligibility_source'], 'EquipParamGem')
        mundane = next(
            affix for affix in payload['affixes']
            if affix['name'] == 'Mundane'
        )
        self.assertEqual(
            mundane['allowed_rarities'],
            ['common', 'rare', 'legendary'],
        )
        legendary = next(
            tier for tier in mundane['tiers']
            if tier['rarity'] == 'legendary'
        )
        self.assertIn('Katana', legendary['compatible_weapon_types'])
        self.assertNotIn('Whip', legendary['compatible_weapon_types'])
        self.assertGreater(legendary['regulation_id'], 0)

    def test_vanilla_api_overlays_regulation_and_keeps_description(self):
        @contextmanager
        def fake_session():
            yield _AowDb()

        request = self.factory.get('/api/soulslike/aow/', {
            'game': 'elden_ring', 'q': 'Cragblade',
        })
        with patch(
            'app.questlog_web.views_pages.get_db_session',
            side_effect=fake_session,
        ):
            payload = json.loads(api_sl_aow(request).content)

        cragblade = payload['aow'][0]
        self.assertTrue(cragblade['regulation_verified'])
        self.assertEqual(cragblade['fp_cost'], 16)
        self.assertEqual(cragblade['fp_costs'], [{'input': 'L2', 'cost': 16}])
        self.assertEqual(cragblade['affinity'], 'Heavy')
        self.assertIn('Occult', cragblade['allowed_affinities'])
        self.assertNotIn('Whip', cragblade['compatible_weapon_types'])
        self.assertIn('Bury the armament', cragblade['description'])

    def test_err_api_replaces_broad_phrase_with_exact_categories(self):
        @contextmanager
        def fake_session():
            yield _AowDb()

        request = self.factory.get('/api/soulslike/err/aow-skills/', {
            'q': 'Cragblade',
        })
        with patch(
            'app.questlog_web.views_pages.get_db_session',
            side_effect=fake_session,
        ):
            payload = json.loads(api_sl_err_aow_skills(request).content)
        self.assertEqual(payload['regulation_version'], VERSIONS['err'])

        cragblade = payload['skills'][0]
        self.assertEqual(cragblade['editorial_armaments'], 'Melee Armaments - No Whips')
        self.assertNotIn('Whip', cragblade['compatible_weapon_types'])
        self.assertNotEqual(cragblade['armaments'], 'Melee Armaments - No Whips')
        self.assertEqual(cragblade['affinity'], 'Gravitational')
        self.assertIn('Fated', cragblade['allowed_affinities'])
        self.assertIn('rocky weapon', cragblade['description'])

    def test_picker_uses_structured_exact_compatibility_and_shows_details(self):
        source = (
            Path(__file__).parent
            / 'questlog_web/templates/questlog_web/soulslike_builder.html'
        ).read_text(encoding='utf-8')
        compatibility = source.split('function aowCompatible', 1)[1].split(
            'function resetPickerSearch', 1
        )[0]
        self.assertIn('compatible_weapon_types', compatibility)
        self.assertIn('entries.some(e => e === wt)', compatibility)
        self.assertIn('function weaponAowTypes', source)
        self.assertNotIn("lower.includes('all melee')", compatibility)
        self.assertIn('Works with ${weaponTypes.length} weapon', source)
        self.assertIn('sl-aow-compatibility-list', source)
        self.assertIn('aowFpLabel(a)', source)
        self.assertIn('Stamina varies by attack', source)
        self.assertIn(
            "exactEnkindlingVariants(a, compatibleWeaponTypes, 'legendary')",
            source,
        )
        self.assertNotIn(
            'weaponRequiresLegendaryAow(equippedWeapon) && !isNoSkillAow(a)',
            source,
        )
        self.assertIn('Only exact Legendary Enkindled variants', source)
        self.assertIn('weapon?.is_somber === true', source)
