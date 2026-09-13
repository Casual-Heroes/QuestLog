from pathlib import Path

from django.test import SimpleTestCase

from app.questlog_web.palworld_breeding import (
    find_special_offspring,
    parent_pairs_for,
    planner_payload,
)


class PalworldBreedingTests(SimpleTestCase):
    def test_special_pair_works_in_either_parent_order(self):
        direct = find_special_offspring('Fuack', 'Flambelle')
        reverse = find_special_offspring('Flambelle', 'Fuack')

        self.assertEqual(direct['child'], 'Fuack Ignis')
        self.assertEqual(reverse['child'], 'Fuack Ignis')

    def test_gender_specific_pair_returns_the_correct_child(self):
        wixen_noct = find_special_offspring(
            'Katress', 'Wixen', gender_a='Male', gender_b='Female'
        )
        katress_ignis = find_special_offspring(
            'Wixen', 'Katress', gender_a='Male', gender_b='Female'
        )

        self.assertEqual(wixen_noct['child'], 'Wixen Noct')
        self.assertEqual(katress_ignis['child'], 'Katress Ignis')

    def test_gender_specific_pair_does_not_guess_without_gender(self):
        self.assertIsNone(find_special_offspring('Katress', 'Wixen'))

    def test_self_only_species_produces_itself(self):
        result = find_special_offspring('Jetragon', 'Jetragon')

        self.assertEqual(result['child'], 'Jetragon')
        self.assertTrue(result['self_only'])

    def test_reverse_target_lookup_lists_special_parents(self):
        pairs = parent_pairs_for('Frostallion Noct')

        self.assertEqual(len(pairs), 1)
        self.assertEqual(pairs[0]['parent_a'], 'Helzephyr')
        self.assertEqual(pairs[0]['parent_b'], 'Frostallion')

    def test_planner_marks_owned_species_and_gender(self):
        payload = planner_payload([
            {'species': 'Katress', 'gender': 'Female', 'count': 2, 'best_iv': 291},
        ])

        self.assertIn('Katress', payload['species'])
        self.assertEqual(payload['owned_stock'][0], {
            'species': 'Katress',
            'species_key': 'katress',
            'gender': 'female',
            'count': 2,
            'best_iv': 291,
        })

    def test_page_explains_limited_matrix_coverage(self):
        template = (
            Path(__file__).resolve().parent
            / 'questlog_web/templates/questlog_web/survival_palworld.html'
        ).read_text(encoding='utf-8')

        self.assertIn('Original QuestLog calculator', template)
        self.assertIn('Generic breeding-power outcomes remain disabled', template)
        self.assertNotIn('Parent and outcome planner is next', template)
