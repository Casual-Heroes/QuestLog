from django.test import SimpleTestCase

from app.questlog_web.soulslike_combat_state import equipped_combat_effects
from app.questlog_web.soulslike_database_release import (
    _equipped_stance_moves,
    _err_builder_regulation,
    _soulslike_stance_moves,
    _saved_build_matchup_context,
    _stance_hits_to_break,
)


STAT_KEYS = (
    'vigor', 'mind', 'endurance', 'strength', 'dexterity',
    'intelligence', 'faith', 'arcane',
)


def build_with_armor(**armor):
    return {
        'tag': 'pve',
        'stats': {key: 30 for key in STAT_KEYS},
        'armor': {slot: {'name': name} for slot, name in armor.items()},
        'weapons': {},
        'talismans': [],
    }


class SoulslikeArmorCombatTests(SimpleTestCase):
    def test_err_current_patch_values_and_stance_policy_are_active(self):
        regulation = _err_builder_regulation()
        self.assertEqual(regulation['regulation_version'], '2.3.7.1')
        self.assertEqual(
            regulation['weapons']['Inseparable Sword']['Standard'][
                'calc_correct_graph_ids'
            ]['0'],
            18,
        )
        self.assertEqual(
            regulation['weapons']['Raptor Talons']['Quality']['attack']['0'],
            66,
        )
        self.assertEqual(
            regulation['armor']['Greathood']['passive']['sheet_modifiers'][
                'statFlat'
            ],
            {'faith': 2, 'intelligence': 2},
        )
        self.assertEqual(
            regulation['weapons']['Milady']['Fated']['attack'],
            {'0': 80, '3': 80},
        )
        self.assertEqual(
            regulation['weapons']["Gargoyle's Greatsword"]['Standard'][
                'scaling'
            ],
            {'dex': 0.275, 'str': 2.2},
        )
        self.assertEqual(
            regulation['weapons']['Golem Fist']['Standard']['attack'],
            {'0': 82},
        )
        self.assertEqual(
            regulation['aec']['40000']['2'],
            {'str': 0.4, 'dex': 0.4, 'int': 0.4, 'fai': 0.8},
        )
        self.assertEqual(
            regulation['talismans']["Erdtree's Favor"]['max_hp_mult'],
            1.0399999618530273,
        )
        self.assertEqual(
            regulation['talismans']["Erdtree's Favor +2"][
                'max_stamina_mult'
            ],
            1.100000023841858,
        )
        stance = _soulslike_stance_moves()['games']['err']
        self.assertEqual(stance['stance_source_release'], '2.3.5.3')
        self.assertEqual(
            [mode['flat_stance'] for mode in stance['skills'][
                "Hoarah Loux's Earthshaker"
            ]['modes']],
            [14.0, 18.0, 0.1, 0.1, 1.0, 0.0],
        )
        frenzy = stance['spells']['7300']
        self.assertEqual(
            [mode['flat_stance'] for mode in frenzy['modes']], [16.0, 16.0],
        )
        self.assertEqual(
            [row['status']['madness'] for row in frenzy['status_contacts']],
            [60.0, 60.0],
        )
        self.assertEqual(
            stance['skill_stance_source']['counts'][
                'site_usable_regulation_candidate_stance'
            ],
            53,
        )
        self.assertIn(
            'ambiguous and shared action routes remain hidden',
            stance['skill_stance_source']['policy'],
        )

    def test_err_weapon_context_skill_uses_equipped_weapon_stance(self):
        matchup = _equipped_stance_moves(
            'err',
            [{
                'slot': 'rh1', 'name': 'Claymore',
                'affinity': 'Standard', 'upgrade_level': 10,
            }],
            [{'slot': 'rh1', 'name': "Lion's Claw"}],
            [],
            boss_stance=120,
        )
        weapon = matchup['weapons'][0]
        mode = matchup['skills'][0]['modes'][0]
        self.assertEqual(mode['stance_formula'], 'weapon_context')
        self.assertEqual(mode['weapon_multiplier'], 3)
        self.assertEqual(mode['stance_damage'], 18)
        self.assertEqual(
            mode['stance_damage'],
            weapon['base_stance'] * mode['weapon_multiplier'],
        )
        self.assertEqual(mode['hits_to_break'], 7)
        self.assertEqual(_stance_hits_to_break(120, 18), 7)

    def test_vanilla_1_17_1_weapon_context_stance_handoff(self):
        stance_release = _soulslike_stance_moves()
        self.assertEqual(
            stance_release['weapon_context_formula'],
            'weapon.saWeaponDamage * atk.atkSuperArmorCorrection / 100',
        )
        self.assertEqual(
            stance_release['hits_to_break_formula'],
            'ceil(boss_stance / stance_damage)',
        )
        release = stance_release['games']['elden_ring']
        source = release['skill_stance_source']
        self.assertEqual(release['stance_source_release'], '1.17.1')
        self.assertEqual(
            source['counts']['site_usable_weapon_context_formula'], 54,
        )
        self.assertEqual(source['site_usable_total'], 94)
        self.assertNotIn('Golden Vow', release['skills'])
        self.assertEqual(len(release['spells']), 164)

        matchup = _equipped_stance_moves(
            'elden_ring',
            [{
                'slot': 'rh1', 'name': 'Claymore',
                'affinity': 'Standard', 'upgrade_level': 10,
            }],
            [{'slot': 'rh1', 'name': "Lion's Claw"}],
            [],
            boss_stance=120,
        )
        modes = matchup['skills'][0]['modes']
        self.assertEqual(modes[0]['stance_formula'], 'weapon_context')
        self.assertEqual(modes[0]['weapon_multiplier'], 6)
        self.assertEqual(modes[0]['stance_damage'], 33)
        self.assertEqual(modes[0]['hits_to_break'], 4)

    def test_unresolved_reforged_skill_does_not_invent_stance(self):
        release = _soulslike_stance_moves()['games']['err']
        skill = release[
            'native_skills'
        ]['1063']
        self.assertEqual(skill['name'], 'Flamelost Upheaval')
        self.assertFalse(skill['hit_chain_verified'])
        self.assertEqual(skill['modes'], [])

        # Golden Vow is a buff. Its pass-two formula candidate is a behavior
        # ID collision with an ordinary weapon attack, not a skill hit.
        self.assertNotIn('Golden Vow', release['skills'])
        self.assertIn(
            603,
            release['skill_stance_source'][
                'excluded_non_damaging_sword_art_ids'
            ],
        )

        matchup = _equipped_stance_moves(
            'err',
            [{
                'slot': 'rh1', 'name': 'Flamelost Greatblades',
                'affinity': 'Standard', 'upgrade_level': 7,
            }],
            [{'slot': 'rh1', 'name': 'Golden Vow'}],
            [],
            boss_stance=140,
        )
        self.assertEqual(matchup['skills'], [])

    def test_err_fingerprint_status_rate_stacks_per_piece(self):
        build = build_with_armor(
            helm='Fingerprint Helm',
            chest='Fingerprint Armor',
            gauntlet='Fingerprint Gauntlets',
            leg='Fingerprint Greaves',
        )
        context = _saved_build_matchup_context('err', build)
        multiplier = context['per_slot']['rh1']['status_multipliers']['madness']
        self.assertAlmostEqual(multiplier, 1.0125 ** 4)
        self.assertEqual(
            context['armor']['totals']['status_buildup_dealt_multipliers']['madness'],
            round(1.0125 ** 4, 8),
        )

    def test_fingerprint_rate_does_not_contaminate_vanilla(self):
        context = _saved_build_matchup_context(
            'elden_ring', build_with_armor(helm='Fingerprint Helm'),
        )
        self.assertEqual(
            context['per_slot']['rh1']['status_multipliers']['madness'], 1,
        )

    def test_err_physick_applies_stance_and_arcane_status_math(self):
        build = build_with_armor()
        build.update({
            'tear_1_name': 'Stonebarb Cracked Tear',
            'tear_2_name': 'Arcane-knot Crystal Tear',
        })
        inactive = _saved_build_matchup_context('err', build)
        active = _saved_build_matchup_context(
            'err', build, physick_active=True,
        )

        self.assertEqual(inactive['stats']['arcane'], 30)
        self.assertEqual(inactive['role_stance']['melee'], 1)
        self.assertEqual(active['stats']['arcane'], 38)
        self.assertEqual(active['role_stance']['melee'], 1.12)
        arcane_tear = next(
            effect for effect in active['effects']
            if effect['name'] == 'Arcane-knot Crystal Tear'
        )
        self.assertTrue(arcane_tear['affects_status_buildup'])
        self.assertTrue(any(
            'global status buildup' in detail
            for detail in arcane_tear['details']
        ))

    def test_err_stonebarb_and_flame_shrouding_apply_exact_effects(self):
        build = build_with_armor()
        build.update({
            'tear_1_name': 'Stonebarb Cracked Tear',
            'tear_2_name': 'Flame-Shrouding Cracked Tear',
        })
        inactive = _saved_build_matchup_context('err', build)
        active = _saved_build_matchup_context(
            'err', build, physick_active=True,
        )

        self.assertEqual(inactive['role_stance']['melee'], 1)
        self.assertEqual(inactive['per_slot']['rh1']['attack']['2'], 1)
        self.assertEqual(active['role_stance']['melee'], 1.12)
        self.assertEqual(active['per_slot']['rh1']['attack']['2'], 1.12)
        self.assertEqual(
            active['combat_state']['stamina_damage_multiplier'], 1.24,
        )
        preview = {
            row['name']: row for row in inactive['physick_preview']
        }
        self.assertTrue(preview['Stonebarb Cracked Tear']['calculation_ready'])
        self.assertTrue(
            preview['Flame-Shrouding Cracked Tear']['calculation_ready']
        )
        self.assertIn(
            'Poise damage ×1.12',
            preview['Stonebarb Cracked Tear']['effects'],
        )
        self.assertTrue(any(
            'Fire' in effect
            for effect in preview['Flame-Shrouding Cracked Tear']['effects']
        ))

    def test_all_calculation_ready_err_tears_have_modifiers(self):
        tears = _err_builder_regulation()['crystal_tears']
        broken = [
            name for name, tear in tears.items()
            if tear.get('calculation_ready') and not tear.get('modifiers')
        ]
        self.assertEqual(broken, [])

    def test_conditional_armor_damage_requires_its_toggle(self):
        build = build_with_armor(helm='White Mask')
        effect = equipped_combat_effects('elden_ring', build)[0]
        inactive = _saved_build_matchup_context('elden_ring', build)
        active = _saved_build_matchup_context(
            'elden_ring', build, active_effect_ids=[effect['id']],
        )
        self.assertEqual(inactive['per_slot']['rh1']['attack']['0'], 1)
        self.assertEqual(active['per_slot']['rh1']['attack']['0'], 1.1)

    def test_bow_armor_does_not_modify_melee_candidates(self):
        context = _saved_build_matchup_context(
            'err', build_with_armor(gauntlet='Blue Silver Bracelets'),
        )
        self.assertEqual(context['role_attack']['melee']['0'], 1)
        self.assertEqual(context['role_attack']['ranged']['0'], 1.02)
