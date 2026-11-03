import json

from django.test import RequestFactory, SimpleTestCase

from app.questlog_web.spell_catalyst_calculations import (
    regulation_held_spell_effects,
    spell_categories_for_name,
)
from app.questlog_web.views_pages import (
    _err_builder_regulation,
    _vanilla_builder_regulation,
    api_sl_weapon_ar_variants,
)


class SpellCatalystCalculationTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_spell_categories_follow_each_games_regulation(self):
        self.assertEqual(spell_categories_for_name("er", "Fia's Mist"), (10,))
        self.assertEqual(spell_categories_for_name("err", "Fia's Mist"), (40,))

    def test_prince_of_death_passive_is_regulation_backed(self):
        effects = regulation_held_spell_effects("err")[33180000]
        death = next(
            effect for effect in effects
            if effect["school_category_ids"] == [40]
        )
        self.assertEqual(death["spell_types"], ["Sorcery"])
        self.assertAlmostEqual(death["damage_multipliers"]["4"], 1.1)

    def test_builder_variants_expose_held_spell_effects_for_both_games(self):
        for regulation in (
            _vanilla_builder_regulation(),
            _err_builder_regulation(),
        ):
            variant = regulation["weapons"]["Prince of Death's Staff"]["Standard"]
            self.assertTrue(variant["held_spell_effects"])

    def test_weapon_variant_api_exposes_school_passives(self):
        request = self.factory.get(
            "/api/soulslike/weapons/Prince%20of%20Death's%20Staff/ar-variants/",
            {"game": "err"},
        )
        payload = json.loads(
            api_sl_weapon_ar_variants(request, "Prince of Death's Staff").content
        )
        standard = next(
            variant for variant in payload["variants"]
            if variant["affinity"] == "Standard"
        )
        death = next(
            effect for effect in standard["held_spell_effects"]
            if effect["school_category_ids"] == [40]
        )
        self.assertEqual(death["spell_types"], ["Sorcery"])
        self.assertAlmostEqual(death["damage_multipliers"]["4"], 1.1)
