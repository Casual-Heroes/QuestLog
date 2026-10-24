from django.test import SimpleTestCase

from app.no_rest_for_the_wicked.calculator import (
    armor_stats,
    calculation_profile,
    calculate_build,
    character_totals,
    equipment_requirements,
    evaluate_curve,
    quiver_stats,
    resistance_reduction,
    shield_stats,
    trinket_stat_ranges,
)


def curve(*points):
    return {
        'Keys': {
            'keyframes': [
                {
                    'time': {'decimal': x},
                    'value': {'decimal': y},
                }
                for x, y in points
            ],
        },
    }


class NrftwCalculatorTests(SimpleTestCase):
    def setUp(self):
        self.config = {
            'enums': {'attribute_type': [
                {'name': 'health', 'value': 0},
                {'name': 'stamina', 'value': 1},
                {'name': 'strength', 'value': 2},
                {'name': 'faith', 'value': 4},
                {'name': 'item_load', 'value': 6},
                {'name': 'focus', 'value': 7},
            ]},
            'balance_sections': {
                'HeroStats': [{
                    'AttributesPerLevel': 3,
                    'BaseStatList': {'m_list': [
                        {'StatType': 6, 'BaseValue': {'decimal': 70}},
                    ]},
                    'StatsList': {'m_list': [
                        {'StatType': 0, 'ModificationType': 0,
                         'Curve': curve((1, 0), (30, 300))},
                    ]},
                }],
                'AttributeScaling': {'Scaling': {'m_list': [
                    {'AttributeType': 0, 'StatType': 0, 'ModificationType': 0,
                     'Curve': curve((10, 100), (20, 190))},
                    {'AttributeType': 1, 'StatType': 1, 'ModificationType': 0,
                     'Curve': curve((10, 50), (20, 90))},
                    {'AttributeType': 6, 'StatType': 6, 'ModificationType': 0,
                     'Curve': curve((10, 100), (20, 200))},
                    {'AttributeType': 7, 'StatType': 2, 'ModificationType': 0,
                     'Curve': curve((10, 100), (20, 240))},
                ]}, 'DoubleRequirementsScalingCurve': curve((1, 10), (5, 16), (9, 23))},
                'Progression': {'TierProgressionCurve': curve((1, 1), (21, 3), (50, 6))},
                'Equipment': {'WeightClassBalance': {'entries': [
                    {'value': {'LoadRatioThreshold': {'decimal': .35},
                               'StaminaRecoveryMultiplier': {'decimal': 1.2}}},
                    {'value': {'LoadRatioThreshold': {'decimal': .6},
                               'StaminaRecoveryMultiplier': {'decimal': 1}}},
                    {'value': {'LoadRatioThreshold': {'decimal': 1},
                               'StaminaRecoveryMultiplier': {'decimal': .8}}},
                ]}},
            },
        }

    def test_curve_clamps_and_interpolates(self):
        data = curve((10, 100), (20, 200))
        self.assertEqual(evaluate_curve(data, 1), 100)
        self.assertEqual(evaluate_curve(data, 15), 150)
        self.assertEqual(evaluate_curve(data, 99), 200)

    def test_character_totals_join_level_and_attribute_curves(self):
        totals = character_totals(self.config, 30, {
            'health': 10, 'stamina': 10, 'focus': 10, 'equip_load': 10,
        })
        self.assertEqual(totals, {
            'health': 400,
            'stamina': 50,
            'focus': 100,
            'equip_load': 170,
        })

    def test_build_calculation_uses_pinned_intrinsic_weapon_level(self):
        calculations = {'weapons': [{
            'item_id': '1',
            'levels': [{'upgrade_level': 30, 'stats': [
                {'stat_type': 0, 'value': {'decimal': 68}},
                {'stat_type': 4, 'value': {'decimal': 20}},
            ]}],
        }]}
        result = calculate_build(
            self.config,
            calculations,
            [{'id': '1', 'weapon': {'damage_school': 'plague'}}],
            {
                'character': {'level': 30, 'attributes': {
                    'health': 10, 'stamina': 10, 'focus': 10, 'equip_load': 10,
                }},
                'sets': [{'weapon': '1', 'level': 30}],
            },
        )
        self.assertEqual(result['weapons'][0]['intrinsic']['0'], 68)
        self.assertEqual(result['load']['known_weight'], 20)
        self.assertEqual(result['load']['name'], 'Light')
        self.assertIsNone(result['weapons'][0]['character_scaled_damage'])

    def test_unconditional_gems_update_totals_but_conditions_do_not(self):
        calculations = {'weapons': [{
            'item_id': '1',
            'levels': [{'upgrade_level': 30, 'stats': [
                {'stat_type': 0, 'value': {'decimal': 100}},
                {'stat_type': 4, 'value': {'decimal': 20}},
            ]}],
        }]}
        gems = [
            {
                'target': 'armor_body', 'slot': 1, 'gem_id': 'stamina',
                'name': 'Emerald', 'effect': 'Max Stamina increased by 15%',
                'calculation': {
                    'classification': 'deterministic',
                    'application': 'character', 'stat': 'stamina',
                    'value': .15,
                },
            },
            {
                'target': 'armor_body', 'slot': 2, 'gem_id': 'physical',
                'name': 'Damage Gem', 'effect': 'Physical Damage increased by 10%',
                'calculation': {
                    'classification': 'deterministic',
                    'application': 'damage', 'stat': 'physical',
                    'value': .10,
                },
            },
            {
                'target': 'weapon_0', 'slot': 1, 'gem_id': 'weight',
                'name': 'Feather', 'effect': 'Item Weight decreased by 30%',
                'calculation': {
                    'classification': 'deterministic',
                    'application': 'equipment', 'stat': 'weight',
                    'value': -.30,
                },
            },
            {
                'target': 'weapon_0', 'slot': 2, 'gem_id': 'focus',
                'name': 'Jewel',
                'effect': 'Enchantment Power increased at Full Focus',
                'calculation': {
                    'classification': 'conditional', 'conditional': True,
                    'application': 'passive', 'stat': 'at_full_focus',
                    'value': .30,
                },
            },
            {
                'target': 'weapon_0', 'slot': 3, 'gem_id': 'lifesteal',
                'name': 'Blood Stone', 'effect': 'Gain 10% Lifesteal',
                'calculation': {
                    'classification': 'deterministic_passive',
                    'application': 'passive', 'stat': 'lifesteal_increased',
                    'stat_label': 'Lifesteal', 'value_kind': 'percent',
                    'value': .10,
                },
            },
        ]
        result = calculate_build(
            self.config,
            calculations,
            [{'id': '1', 'weapon': {'damage_school': 'physical'}}],
            {
                'character': {'level': 30, 'attributes': {
                    'health': 10, 'stamina': 10, 'focus': 10,
                    'equip_load': 10,
                }},
                'sets': [{'weapon': '1', 'level': 30}],
            },
            gem_effects=gems,
        )

        self.assertEqual(result['character']['stamina'], 57.5)
        self.assertEqual(result['weapons'][0]['intrinsic']['0'], 100)
        self.assertEqual(result['weapons'][0]['calculated']['0'], 110)
        self.assertEqual(result['weapons'][0]['calculated']['4'], 14)
        self.assertEqual(result['load']['known_weight'], 14)
        effect_rows = {row['gem_id']: row for row in result['gem_effects']}
        self.assertTrue(effect_rows['stamina']['applied_to_totals'])
        self.assertTrue(effect_rows['physical']['applied_to_totals'])
        self.assertFalse(effect_rows['focus']['applied_to_totals'])
        self.assertFalse(effect_rows['focus']['baseline_included'])
        self.assertTrue(effect_rows['lifesteal']['applied_to_totals'])
        self.assertEqual(result['gem_passive_totals']['lifesteal_increased'], {
            'stat': 'lifesteal_increased',
            'label': 'Lifesteal',
            'value': .1,
            'value_kind': 'percent',
        })

    def test_resistance_uses_exported_curve(self):
        elements = {'resistance_formulas': {
            'ArmorResistanceCurve': curve((0, 0), (50, .2), (200, .5), (400, .7)),
        }}
        self.assertAlmostEqual(resistance_reduction(elements, 125), .35)

    def test_calculation_profile_is_pinned_to_early_access_build(self):
        self.config['game'] = {'steam_build_id': '22928553'}
        self.assertEqual(calculation_profile(self.config), {
            'id': 'early_access-22928553-v2',
            'channel': 'early_access',
            'revision': 2,
            'steam_build_id': '22928553',
        })

    def test_equipment_requirements_decode_attribute_mask_and_drop_tier(self):
        item = {'gameplay': {'BaseAttributes': 20, 'DropLevel': 21}}
        self.assertEqual(equipment_requirements(self.config, item), [
            {'attribute': 'strength', 'value': 13},
            {'attribute': 'faith', 'value': 13},
        ])

    def test_armor_stats_apply_item_level_and_body_slot_rules(self):
        identity = {
            'ValueMultiplier': {'decimal': 1},
            'GrowthMultiplier': {'decimal': 1},
            'ValueOffset': {'decimal': 0},
            'IntervalModifier': {'decimal': 0},
            'IgnoreValue': False,
        }
        body_modifiers = [identity, identity, {
            **identity, 'ValueMultiplier': {'decimal': 4},
            'GrowthMultiplier': {'decimal': 0},
        }]
        self.config['balance_sections']['Armor'] = [{
            'CoreStatScaling': {'entries': [
                {'key': 0, 'value': {
                    'Value': {'decimal': 40}, 'Growth': {'decimal': 10},
                    'Interval': {'decimal': 0}, 'PercentageStat': False,
                }},
                {'key': 2, 'value': {
                    'Value': {'decimal': 10}, 'Growth': {'decimal': 0},
                    'Interval': {'decimal': 0}, 'PercentageStat': False,
                }},
            ]},
            'ArmorTypeCoreStatModifiers': {'entries': [
                {'key': 0, 'value': [0, 1, 2]},
                {'key': 1, 'value': [identity, identity, identity]},
                {'key': 2, 'value': [0, 1, 2]},
                {'key': 3, 'value': [identity, identity, identity]},
                {'key': 4, 'value': [0, 1, 2]},
            ]},
            '_serializer_entries': [{
                'key': body_modifiers,
                'value': {'entries': []},
            }],
        }]
        item = {
            'item_types': {'ArmourType': 2},
            'gameplay': {'ItemCoreStatsModifiers': [
                [0, 2], [identity, identity],
            ]},
        }
        self.assertEqual(armor_stats(self.config, item, 3), {
            'armor': 60.0,
            'weight': 40.0,
        })

    def test_build_calculation_includes_equipped_armor_weight(self):
        identity = {
            'ValueMultiplier': {'decimal': 1},
            'GrowthMultiplier': {'decimal': 1},
            'ValueOffset': {'decimal': 0},
            'IntervalModifier': {'decimal': 0},
            'IgnoreValue': False,
        }
        self.config['balance_sections']['Armor'] = [{
            'CoreStatScaling': {'entries': [
                {'key': 0, 'value': {
                    'Value': {'decimal': 40}, 'Growth': {'decimal': 10},
                    'Interval': {'decimal': 0}, 'PercentageStat': False,
                }},
                {'key': 2, 'value': {
                    'Value': {'decimal': 10}, 'Growth': {'decimal': 0},
                    'Interval': {'decimal': 0}, 'PercentageStat': False,
                }},
            ]},
            'ArmorTypeCoreStatModifiers': {'entries': [
                {'key': 0, 'value': [0, 2]},
                {'key': 1, 'value': [identity, identity]},
                {'key': 2, 'value': [0, 2]},
                {'key': 3, 'value': [identity, identity]},
                {'key': 4, 'value': [0, 2]},
            ]},
            '_serializer_entries': [{
                'key': [identity, {
                    **identity,
                    'ValueMultiplier': {'decimal': 4},
                    'GrowthMultiplier': {'decimal': 0},
                }],
                'value': {'entries': []},
            }],
        }]
        result = calculate_build(
            self.config,
            {'weapons': []},
            [{'id': 'coat', 'category': 'armor',
              'item_types': {'ArmourType': 2}}],
            {
                'character': {'level': 30, 'attributes': {
                    'health': 10, 'stamina': 10, 'focus': 10,
                    'equip_load': 10,
                }},
                'armor': {'body': 'coat'},
                'armor_levels': {'body': 3},
            },
        )
        self.assertEqual(result['armor'][0]['intrinsic']['armor'], 60)
        self.assertEqual(result['armor_totals']['armor'], 60)
        self.assertEqual(result['load']['known_weight'], 40)
        self.assertTrue(result['coverage']['armor_stats'])

    def test_shield_stats_recover_medium_shield_serializer_tail(self):
        identity = {
            'ValueMultiplier': {'decimal': 1},
            'GrowthMultiplier': {'decimal': 1},
            'ValueOffset': {'decimal': 0},
            'IntervalModifier': {'decimal': 0},
            'IgnoreValue': False,
        }
        weight_x20 = {**identity, 'ValueMultiplier': {'decimal': 20}}
        self.config['balance_sections']['Shield'] = {
            'CoreStatScaling': {'entries': [
                {'key': 0, 'value': {'Value': {'decimal': 40}, 'Growth': {'decimal': 10}}},
                {'key': 2, 'value': {'Value': {'decimal': 1}, 'Growth': {'decimal': 0}}},
            ]},
            'ShieldTypeCoreStatModifiers': {'entries': [
                {'key': 0, 'value': [0, 2]},
                {'key': 31, 'value': [identity, identity]},
                {'key': 33, 'value': [0, 2]},
                {'key': 34, 'value': [identity, identity]},
            ]},
            'entries': [
                {'key': 0, 'value': identity},
                {'key': 2, 'value': weight_x20},
            ],
            '_conflicting_fragments': [],
        }
        stats = shield_stats(
            self.config,
            {'item_types': {'ShieldType': 33}},
            upgrade_level=3,
        )
        self.assertEqual(stats, {'shield_armor': 60.0, 'weight': 20.0})

    def test_quiver_stats_use_concrete_type_serializer_tail(self):
        identity = {
            'ValueMultiplier': {'decimal': 1},
            'GrowthMultiplier': {'decimal': 1},
            'ValueOffset': {'decimal': 0},
            'IntervalModifier': {'decimal': 0},
            'IgnoreValue': False,
        }
        self.config['balance_sections']['Quiver'] = {
            'CoreStatScaling': {'entries': [
                {'key': 0, 'value': {'Value': {'decimal': 1}, 'Growth': {'decimal': 0}}},
                {'key': 2, 'value': {'Value': {'decimal': 10}, 'Growth': {'decimal': 0}}},
            ]},
            'QuiverTypeCoreStatModifiers': {'entries': []},
            'entries': [
                {'key': 0, 'value': {**identity, 'ValueMultiplier': {'decimal': 5}}},
                {'key': 2, 'value': identity},
            ],
        }
        self.assertEqual(
            quiver_stats(self.config, {'item_types': {'QuiverType': 1}}),
            {'attack_stamina_cost': 5.0, 'weight': 10.0},
        )

    def test_ring_ranges_and_selected_rolls_are_calculated_separately(self):
        identity = {
            'ValueMultiplier': {'decimal': 1},
            'GrowthMultiplier': {'decimal': 1},
            'ValueOffset': {'decimal': 0},
            'IntervalModifier': {'decimal': 0},
            'IgnoreValue': False,
        }
        self.config['balance_sections']['Trinket'] = {
            'CoreStatScaling': {'entries': [{
                'key': 0,
                'value': {
                    'Value': {'decimal': -.1},
                    'Growth': {'decimal': 0},
                    'Interval': {'decimal': .6},
                },
            }]},
            'RandomCoreStatsCount': 2,
        }
        item = {'gameplay': {'ItemCoreStatsModifiers': [[0], [identity]]}}
        self.assertEqual(trinket_stat_ranges(self.config, item), {
            'fire_damage_taken': {'minimum': -0.1, 'maximum': 0.5},
        })
        result = calculate_build(
            self.config,
            {'weapons': []},
            [{'id': 'ring', 'category': 'trinket', **item}],
            {
                'character': {'level': 1, 'attributes': {}},
                'rings': ['ring', '', ''],
                'ring_rolls': [[{
                    'stat': 'fire_damage_taken', 'interval': 0.5,
                }], [], []],
            },
        )
        self.assertEqual(result['rings'][0]['selected_rolls'], [{
            'stat': 'fire_damage_taken',
            'interval': 0.5,
            'value': 0.2,
        }])
        self.assertEqual(result['ring_totals'], {'fire_damage_taken': 0.2})
        self.assertTrue(result['coverage']['equipped_ring_rolls'])
