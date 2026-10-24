from pathlib import Path

from django.template.loader import get_template
from django.test import SimpleTestCase

from app.questlog_web.views_soulslike_data import _dataset_payload


class SoulslikeWeaponComparisonSurfaceTests(SimpleTestCase):
    def test_shared_database_supports_each_shared_weapon_catalog(self):
        source = get_template(
            "questlog_web/soulslike_database.html",
        ).template.source
        self.assertIn("Side-by-side comparison", source)
        for game in (
            "elden_ring", "err", "dragons_dogma_2", "nrftw",
            "mortal_shell_2", "remnant_2",
        ):
            self.assertIn(game, source)
        self.assertIn("Compare up to four maximum-upgrade affinities", source)
        self.assertIn("data-remove-comparison", source)
        self.assertIn("Status buildup", source)
        self.assertIn("Best selected", source)

    def test_ms2_comparison_uses_verified_tarstone_relationships(self):
        source = get_template(
            "questlog_web/soulslike_database.html",
        ).template.source
        self.assertIn("compatible_upgrade_ids", source)
        self.assertIn("Combat · blue slot", source)
        self.assertIn("Ability · purple slot", source)
        self.assertIn("Infusion · red slot", source)
        self.assertIn("ms2TarstoneUrl", source)
        self.assertIn("ms2TarstonePath", source)
        self.assertIn("renderMortalShell2Comparison", source)
        self.assertIn("Weapon damage multiplier at each upgrade checkpoint", source)
        self.assertIn("Guard capacity: the meter spent while blocking", source)
        self.assertIn("ms2TarstoneComparisonCards", source)
        self.assertIn("View all ${number(levels.length)} levels", source)
        self.assertIn("Max Lv ${number(maximum.level)}", source)
        self.assertIn("grid-cols-2 gap-2", source)
        self.assertIn("% from level 0", source)
        self.assertIn("scope=ms2-reference-v2", source)
        self.assertIn("cache:'no-store'", source)
        self.assertIn("verified compatible Tarstones exist", source)
        self.assertIn("ms2-weapon-catalog-data", source)
        self.assertIn("embeddedCatalog.textContent", source)
        self.assertIn('id="database-arm-filter"', source)
        self.assertIn("Primary weapons", source)
        self.assertIn("Sidearms", source)
        self.assertIn("item.armType === arm", source)
        self.assertIn("item.kind === 'melee' ? 'primary'", source)
        self.assertIn("query.set('arm', armFilter.value)", source)
        self.assertNotIn("total ${change > 0 ? '+' : ''}", source)
        self.assertIn('colspan="${activeColumns.length}"', source)
        self.assertIn("Choose one Combat, one Ability, and one Infusion", source)
        self.assertNotIn(
            "Open verified attacks, progression, and compatible Tarstones",
            source,
        )

        payload = _dataset_payload("ms2_reference")
        self.assertEqual(
            {
                kind: sum(weapon.get("kind") == kind for weapon in payload["weapons"])
                for kind in ("melee", "sidearm")
            },
            {"melee": 11, "sidearm": 8},
        )
        axatana = next(
            weapon for weapon in payload["weapons"]
            if weapon["name"] == "Axatana"
        )
        self.assertEqual(axatana["compatible_upgrade_count"], 7)
        self.assertEqual(
            axatana["compatible_upgrade_count"],
            len(axatana["compatible_upgrade_ids"]),
        )
        self.assertEqual(len(axatana["compatible_upgrades"]), 7)
        self.assertEqual(
            {stone["source_id"] for stone in axatana["compatible_upgrades"]},
            set(axatana["compatible_upgrade_ids"]),
        )
        self.assertEqual(
            {stone["system_class"] for stone in axatana["compatible_upgrades"]},
            {"combat", "ability", "infusion"},
        )
        weapon_tarstone_ids = {
            stone["source_id"] for stone in payload["weapon_tarstones"]
        }
        self.assertEqual(len(weapon_tarstone_ids), 66)
        for weapon in payload["weapons"]:
            self.assertEqual(
                weapon["compatible_upgrade_count"],
                len(weapon["compatible_upgrade_ids"]),
            )
            self.assertEqual(
                weapon["compatible_upgrade_count"],
                len(weapon["compatible_upgrades"]),
            )
            self.assertEqual(
                set(weapon["compatible_upgrade_ids"]),
                {
                    stone["source_id"]
                    for stone in weapon["compatible_upgrades"]
                },
            )
            self.assertTrue(all(
                stone["system_class"] in {"combat", "ability", "infusion"}
                for stone in weapon["compatible_upgrades"]
            ))
            self.assertTrue(
                set(weapon["compatible_upgrade_ids"]).issubset(
                    weapon_tarstone_ids
                )
            )

        card_source = get_template(
            "questlog_web/partials/ms2_tarstone_card.html",
        ).template.source
        self.assertIn('id="tarstone-{{ stone.source_id }}"', card_source)
        self.assertIn('href="#tarstone-{{ stone.source_id }}"', card_source)
        self.assertNotIn("does not expose a numeric level curve", card_source)

    def test_ms2_support_tarstones_publish_available_effect_data(self):
        payload = _dataset_payload("ms2_reference")
        support = {
            stone["source_id"]: stone
            for stone in payload["tarstones"]
            if stone.get("category") == "support"
        }
        self.assertEqual(len(support), 23)
        self.assertTrue(all(stone["levels"] for stone in support.values()))
        lantern = support["Support_BlackLantern"]
        self.assertEqual(lantern["max_level"], 3)
        self.assertEqual(
            [level["metrics"][0]["display"] for level in lantern["levels"]],
            ["10%", "20%", "30%"],
        )
        vow = support["Support_ForsakenVow"]
        self.assertEqual(
            [level["metrics"][0]["display"] for level in vow["levels"]],
            ["+50%", "+75%", "+100%"],
        )
        self.assertEqual(support["Support_DungeonRespawn"]["name"], "Egon's Stone")
        glimpse = support["Support_Glimpse"]
        self.assertNotIn("glimpsebreak", glimpse["levels"][0]["effect"])
        self.assertEqual(
            [metric["display"] for metric in glimpse["levels"][0]["metrics"]],
            ["20", "3"],
        )

    def test_remnant_catalog_has_selected_weapon_matrix(self):
        source = get_template(
            "questlog_web/partials/r2_database_catalog.html",
        ).template.source
        self.assertIn("r2-comparison-title", source)
        self.assertIn("data-r2-max-damage", source)
        self.assertIn("data-r2-compare", source)

    def test_nrftw_catalog_compares_intrinsic_values_and_links_configuration(self):
        source = get_template(
            "questlog_web/nrftw_weapons.html",
        ).template.source
        self.assertIn("nrftw-comparison-title", source)
        self.assertIn("Configure in builder", source)
        self.assertIn("data-nrftw-compare", source)

    def test_crimson_desert_exposes_all_enhancement_tiers(self):
        source = get_template(
            "questlog_web/soulslike_crimson_desert.html",
        ).template.source
        self.assertIn("All enhancement tiers", source)
        self.assertIn("Compare {{ row.stats_by_tier|length }} tiers", source)

    def test_enshrouded_rarity_matrix_updates_with_the_roll(self):
        source = get_template("enshrouded/catalog_detail.html").template.source
        self.assertIn("Rarity comparison at this dropped level", source)
        self.assertIn('id="ens-rarity-comparison"', source)
        script = Path(
            "app/enshrouded/static/enshrouded/weapon-roll.js",
        ).read_text(encoding="utf-8")
        self.assertIn("rarityComparison.replaceChildren", script)
        self.assertIn("weaponDamage(droppedLevel + cap)", script)
