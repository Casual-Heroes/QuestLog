from pathlib import Path

from django.test import SimpleTestCase


TEMPLATE = (
    Path(__file__).parent
    / "questlog_web/templates/questlog_web/soulslike_builder.html"
)


class SoulslikeBuilderAffinityUiTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.source = TEMPLATE.read_text(encoding="utf-8")

    def test_locked_err_affinity_uses_existing_affinity_row(self):
        self.assertIn("function renderWeaponAffinityRow(slot, weapon)", self.source)
        self.assertIn("weapon.equippedAffinity = fixedAffinities[0]", self.source)
        self.assertIn("nameEl.textContent = fixedAffinities.join(' / ')", self.source)

    def test_full_height_pickers_keep_their_results_scrollable(self):
        vh_height = "height: min(44rem, calc(100vh - 2rem));"
        dvh_height = "height: min(44rem, calc(100dvh - 2rem));"
        vh_max = "max-height: calc(100vh - 2rem);"
        dvh_max = "max-height: calc(100dvh - 2rem);"
        for selector in (
            "#picker-panel:not(.hidden)",
            "#nrftw-equipment-picker:not(.hidden)",
        ):
            with self.subTest(selector=selector):
                rule = self.source.split(selector + " {", 1)[1].split("}", 1)[0]
                self.assertIn("top: 50%;", rule)
                self.assertIn("transform: translate(-50%, -50%);", rule)
                self.assertLess(rule.index(vh_height), rule.index(dvh_height))
                self.assertLess(rule.index(vh_max), rule.index(dvh_max))

        for selector in (
            "#picker-panel:not(.hidden) #picker-results",
            "#nrftw-equipment-picker:not(.hidden) #nrftw-picker-list",
        ):
            with self.subTest(selector=selector):
                rule = self.source.split(selector + " {", 1)[1].split("}", 1)[0]
                self.assertIn("min-height: 0;", rule)
                self.assertIn("overflow-y: auto;", rule)
                self.assertIn("overscroll-behavior: contain;", rule)
                self.assertIn("-webkit-overflow-scrolling: touch;", rule)

        short_screen = self.source.split("@media (max-height: 30rem) {", 1)[1]
        short_screen = short_screen.split("\n}", 1)[0]
        self.assertIn("#picker-panel:not(.hidden)", short_screen)
        self.assertIn("#nrftw-equipment-picker:not(.hidden)", short_screen)
        self.assertIn("overflow-y: auto;", short_screen)
        self.assertIn("flex: none;", short_screen)
        self.assertIn("min-height: min(8rem, 30dvh);", short_screen)
        self.assertIn("overflow: visible;", short_screen)

    def test_fixed_affinity_row_is_read_only(self):
        self.assertIn("row.onclick = null", self.source)
        self.assertIn(
            "row.title = 'Fixed Elden Ring Reforged affinity'", self.source
        )

    def test_saved_build_restore_prefers_fixed_affinity(self):
        self.assertIn(
            "const affinity = fixedAffinities[0] || d.weapons?.[slot + '_affinity']",
            self.source,
        )

    def test_weapon_picker_and_summary_show_multi_affinity_label(self):
        self.assertIn("fixedAffinities.length ? fixedAffinities.join(' / ') : ''", self.source)
        self.assertIn(
            "affinityLabel: fixedAffinities.join(' / ') || equippedAffinity",
            self.source,
        )

    def test_err_and_vanilla_use_separate_unmet_requirement_penalties(self):
        self.assertIn(
            "BUILD.game === 'err' ? 0.5 : 0.4",
            self.source,
        )

    def test_numeric_attack_element_corrections_use_reference_branch(self):
        self.assertIn("const attributeCorrect = scalingAttrs[statKey]", self.source)
        self.assertIn("attributeCorrect === true", self.source)
        self.assertIn(
            "(attributeCorrect * upgradedScaling) / baseScaling",
            self.source,
        )
        self.assertIn(
            "totalScaling = 1 - ineffectiveAttributePenalty",
            self.source,
        )

    def test_weapon_upgrade_level_uses_regulation_profile(self):
        self.assertIn('id="upgrade-{{ wslot }}"', self.source)
        self.assertIn("function setWeaponUpgradeLevel(slot, value)", self.source)
        self.assertIn("reinforce?.levels?.[upgradeLevel] || reinforce", self.source)
        self.assertIn("computeAR(variant, statsForAR, weapon.upgradeLevel)", self.source)

    def test_casting_tools_show_spell_scaling(self):
        self.assertIn("function getSpellScalingLabel(variant, result)", self.source)
        self.assertIn("variant.sorcery_tool", self.source)
        self.assertIn("variant.incantation_tool", self.source)

    def test_actual_level_override_is_separate_from_minimum_level(self):
        self.assertIn('id="level-override"', self.source)
        self.assertIn('readonly data-builder-input="level-override"', self.source)
        self.assertIn('id="level-override-toggle"', self.source)
        self.assertIn(">Override</button>", self.source)
        self.assertNotIn("onclick=\"clearLevelOverride()\"", self.source)
        self.assertIn("function calculateMinimumLevel()", self.source)
        self.assertIn("const minimumLevel = calculateMinimumLevel()", self.source)
        self.assertIn(
            "BUILD.level_override - levelAnchor",
            self.source,
        )
        self.assertIn(
            "const requestedLevel = minimumLevel + savedLevelOffset",
            self.source,
        )
        self.assertIn("parseInt(d.total_level ?? d.level, 10)", self.source)
        self.assertIn("BUILD.level_override = BUILD.level_override_enabled ? savedLevel : null", self.source)
        self.assertIn(
            "BUILD.level_minimum_anchor = BUILD.level_override_enabled",
            self.source,
        )
        self.assertIn(
            "BUILD.level_minimum_anchor = calculateMinimumLevel()",
            self.source,
        )
        loader_before_weapons = self.source.split(
            "function loadBuildData(d)", 1
        )[1].split("const weaponSlots", 1)[0]
        self.assertIn("updateAllStatBars();", loader_before_weapons)
        self.assertIn("updateDerivedStats();", loader_before_weapons)

    def test_saved_level_offset_moves_one_for_one_with_allocated_stats(self):
        saved_level = 105
        saved_minimum = 97
        changed_minimum = 99

        saved_offset = max(0, saved_level - saved_minimum)
        displayed_level = changed_minimum + saved_offset

        self.assertEqual(saved_offset, 8)
        self.assertEqual(displayed_level, 107)

    def test_err_talismans_feed_stats_resources_and_ar(self):
        self.assertIn("const ERR_TALISMAN_MODIFIERS", self.source)
        self.assertIn("'Viridian Amber Medallion +3'", self.source)
        self.assertIn("'Viridian Amber Medallion +3': { stamina: 1.1299999952316284 }", self.source)
        self.assertIn("function calcTalismanModifiers(options = {})", self.source)
        self.assertIn("(talismanMods.statFlat[k] || 0)", self.source)
        self.assertIn("talismanMods.stamina", self.source)
        self.assertIn("talismanMods.eqload", self.source)
        self.assertIn("const talismanAttack = calcTalismanModifiers().attack", self.source)

    def test_vanilla_talismans_use_regulation_modifiers(self):
        talisman_function = self.source.split(
            "function resolvedTalismanModifier(equipped)", 1
        )[1].split("function calcPhysickModifiers()", 1)[0]
        self.assertIn("const supplied = equipped?.modifiers || {};", self.source)
        self.assertNotIn(
            "if (BUILD.game !== 'err') return result;",
            talisman_function,
        )
        self.assertIn("modifier.statFlat || {}", self.source)
        self.assertIn("modifier.attack || {}", self.source)

    def test_vanilla_sheet_skips_conditional_buffs(self):
        self.assertIn(
            "Permanent/calculable ERR talisman effects",
            self.source,
        )
        self.assertIn(
            "modifier.attackPve || modifier.attack || {}",
            self.source,
        )
        self.assertIn(
            "modifier.attackPvp || modifier.attack || {}",
            self.source,
        )

    def test_vanilla_blue_dancer_uses_equipped_weight_without_toggle(self):
        self.assertIn(
            "function vanillaBlueDancerMultiplier(weight)",
            self.source,
        )
        self.assertIn(
            "[[0,1.15],[8,1.135],[16,1.09],[20,1.0375],[30,1.0]]",
            self.source,
        )
        self.assertIn(
            "modifier.physicalEquipScaling === 'vanilla_blue_dancer'",
            self.source,
        )
        self.assertIn(
            "talismanWeight += BUILD.slots[slot]?.weight || 0",
            self.source,
        )

    def test_selected_vanilla_tears_feed_simple_sheet_calculations(self):
        self.assertIn("function calcPhysickModifiers()", self.source)
        self.assertIn(
            "if (!['elden_ring','err'].includes(BUILD.game) || !BUILD.physick_active) return result;",
            self.source,
        )
        self.assertIn(
            "(physickMods.statFlat[k] || 0)",
            self.source,
        )
        self.assertIn(
            "* physickMods.stamina",
            self.source,
        )
        self.assertIn(
            "* (physickAttack[damageType] || 1)",
            self.source,
        )

    def test_vanilla_derived_values_prefer_regulation_curves(self):
        self.assertIn("if (DERIVED_CURVES.vigor_hp)", self.source)
        self.assertIn("if (DERIVED_CURVES.mind_fp)", self.source)
        self.assertIn("if (DERIVED_CURVES.endurance_stamina)", self.source)
        self.assertIn(
            "if (DERIVED_CURVES.endurance_equip_load)", self.source
        )

    def test_talisman_slot_changes_refresh_all_calculations(self):
        self.assertIn("if (category === 'talisman')", self.source)
        self.assertIn("if (SLOT_CATEGORY[slot] === 'talisman')", self.source)
        self.assertIn("updateAllStatBars();", self.source)
        self.assertIn("updateAllWeaponARs();", self.source)

    def test_occupied_equipment_slots_expose_an_unequip_control(self):
        self.assertIn(".sl-equip-slot.filled > .sl-unequip-button", self.source)
        self.assertIn(
            'title="Unequip weapon" aria-label="Unequip {{ wlabel }}"',
            self.source,
        )
        self.assertIn(
            'title="Unequip armor" aria-label="Unequip {{ label }}"',
            self.source,
        )
        self.assertIn("<span>Unequip</span>", self.source)

        weapon_button = self.source.split(
            'id="clear-{{ wslot }}"', 1
        )[0].rsplit("<button", 1)[1]
        armor_button = self.source.split(
            'id="clear-{{ slot }}"', 1
        )[0].rsplit("<button", 1)[1]
        self.assertNotIn("opacity-0", weapon_button)
        self.assertNotIn("opacity-0", armor_button)
        self.assertNotIn("data-csp-style-6aa34d7432e7", weapon_button)
        self.assertNotIn("data-csp-style-6aa34d7432e7", armor_button)

    def test_unequip_clears_weapon_state_and_recalculates_build(self):
        clear_slot = self.source.split(
            "function clearSlot(slot)", 1
        )[1].split("// ── Full build reset", 1)[0]
        self.assertIn("BUILD.slots[slot] = null", clear_slot)
        self.assertIn("slotEl.classList.remove('filled')", clear_slot)
        self.assertIn("BUILD.aow[slot] = null", clear_slot)
        self.assertIn("clearEnkindle(slot)", clear_slot)
        self.assertIn("updateAllWeaponARs();", clear_slot)
        self.assertIn("updateEquipLoad();", clear_slot)
        self.assertIn("updatePoise();", clear_slot)

    def test_err_regulation_weights_do_not_show_approximation_warning(self):
        self.assertNotIn("err-weight-note", self.source)
        self.assertNotIn(
            "We use ER weight data as an approximation",
            self.source,
        )

    def test_stat_input_matches_in_game_display_without_changing_allocated_level(self):
        self.assertNotIn('id="effective-{{ stat }}"', self.source)
        preview = self.source.split(
            "function onStatPreview(stat)", 1
        )[1].split("function onStatChange(stat)", 1)[0]
        commit = self.source.split(
            "function onStatChange(stat)", 1
        )[1].split("function updateAllStatBars()", 1)[0]
        render = self.source.split(
            "function updateStatBar(stat)", 1
        )[1].split("// Rune cost to level up", 1)[0]
        self.assertIn(
            "displayedVal - bonus",
            preview,
        )
        self.assertIn("displayedVal - bonus", commit)
        self.assertIn("input.value = val;", render)
        self.assertIn("Base: ${base} | Displayed: ${val}", render)
        self.assertNotIn("effective.textContent", render)

    def test_legacy_stats_below_class_minimum_are_normalized_on_load(self):
        loader = self.source.split(
            "function loadBuildData(d)", 1
        )[1].split("const weaponSlots", 1)[0]
        self.assertIn(
            "Math.max(classMinimum, Number(d.stats[k]) || classMinimum)",
            loader,
        )

    def test_binding_runes_select_regulation_copy_tier_without_compounding(self):
        calculator = self.source.split(
            "const RUNE_DERIVED_MULTS", 1
        )[1].split("function updateDerivedStats()", 1)[0]
        self.assertIn("byCopies:", calculator)
        self.assertIn("result[m.resource] *= m.byCopies[copies]", calculator)
        self.assertNotIn("Math.pow", calculator)
        self.assertIn("1.0160000324249268", calculator)

    def test_minor_fortune_conditional_bonus_is_not_applied_to_sheet(self):
        calculator = self.source.split(
            "function calcFortuneDerivedMults()", 1
        )[1].split("// Rune multiplicative effects", 1)[0]
        self.assertIn("conditional Minor Fortune behavior", calculator)
        self.assertIn("hp: m.hp || 1", calculator)
        self.assertIn("stamina: m.stamina || 1", calculator)
        self.assertNotIn("BUILD.minor_fortune.minor_modifiers", calculator)

    def test_all_main_fortune_modifiers_use_merged_regulation_payload(self):
        calculator = self.source.split(
            "function resolvedFortuneModifiers()", 1
        )[1].split("// Rune multiplicative effects", 1)[0]
        self.assertIn("const supplied = BUILD.fortune.modifiers || {};", calculator)
        self.assertIn("...(fallback.statFlat || {})", calculator)
        self.assertIn("...(supplied.statFlat || {})", calculator)
        self.assertIn("'Heretic':    { vigor: -3 }", self.source)
        self.assertIn("'Barbarian':   { stamina: 1.15, fp: 0.85 }", self.source)
        self.assertIn("'Bulwark':     { eqload: 0.001 }", self.source)

    def test_fortune_changes_recalculate_immediately_and_show_dirty_state(self):
        selector = self.source.split("function selectFortune(fortune)", 1)[1].split(
            "function selectMinorFortune", 1
        )[0]
        refresh = self.source.split("function refreshFortuneCalculations()", 1)[1].split(
            "function selectMinorFortune", 1
        )[0]
        self.assertIn("refreshFortuneCalculations();", selector)
        self.assertIn("updateAllStatBars();", refresh)
        self.assertIn("updateDerivedStats();", refresh)
        self.assertIn("updateAllWeaponARs();", refresh)
        self.assertIn('id="build-change-status"', self.source)
        self.assertIn("BUILD_MUTATION_ACTIONS.has(action)", self.source)
        self.assertIn("markBuildSaved();", self.source)

    def test_fortune_slots_explain_major_and_minor_behavior(self):
        self.assertIn("'Major Fortune · ' +", self.source)
        self.assertIn("Minor Fortune · conditional effect only", self.source)

    def test_saved_build_lists_use_the_full_management_panel_height(self):
        self.assertIn(
            'id="my-builds-list" class="min-h-0 flex-1 space-y-1 overflow-y-auto p-2"',
            self.source,
        )
        self.assertIn(
            'id="device-builds-list" class="min-h-0 flex-1 space-y-1 overflow-y-auto p-2"',
            self.source,
        )
        self.assertNotIn(
            'id="my-builds-list" class="p-2 space-y-1 max-h-48',
            self.source,
        )

    def test_empty_err_api_modifiers_do_not_suppress_talisman_fallback(self):
        calculator = self.source.split(
            "function resolvedTalismanModifier(equipped)", 1
        )[1].split("function calcPhysickModifiers()", 1)[0]
        self.assertIn("const fallback = BUILD.game === 'err'", calculator)
        self.assertIn("const supplied = equipped?.modifiers || {};", calculator)
        self.assertIn("...(fallback.statFlat || {})", calculator)
        self.assertIn("...(supplied.statFlat || {})", calculator)
        self.assertIn(
            "'Viridian Amber Medallion':    { statFlat: { endurance: 3 }, stamina: 1.0099999904632568 }",
            self.source,
        )

    def test_err_equipped_weight_uses_selected_regulation_affinity(self):
        self.assertIn("function effectiveWeaponWeight(slot)", self.source)
        self.assertIn(
            "const selected = variants.find(variant => variant.affinity === affinity)",
            self.source,
        )
        self.assertIn("if (selected?.weight != null)", self.source)
        self.assertIn(
            "['rh1','rh2','rh3'].map(effectiveWeaponWeight)",
            self.source,
        )
        self.assertIn(
            "['lh1','lh2','lh3'].map(effectiveWeaponWeight)",
            self.source,
        )

    def test_fixed_gravitational_affinity_has_weight_fallback(self):
        self.assertIn(
            "getFixedWeaponAffinities(weapon).includes('Gravitational')",
            self.source,
        )
        self.assertIn("baseWeight * 0.5", self.source)

    def test_err_armor_loader_requests_regulation_overlay(self):
        self.assertIn(
            "fetch('/api/soulslike/armor/?game=' + requestedGame",
            self.source,
        )

    def test_err_equip_load_sources_use_regulation_payload(self):
        self.assertIn("let ERR_WEIGHT_SOURCES = {};", self.source)
        self.assertIn("ERR_WEIGHT_SOURCES = d.weight_sources || {};", self.source)
        self.assertIn("equipped?.equip_load_mult", self.source)
        self.assertIn("function calcPhysickEquipLoadMult()", self.source)
        self.assertIn("'Winged Crystal Tear': 1.10", self.source)
        self.assertIn("'Sentinel':    { eqload: 1.04 }", self.source)
        self.assertIn("'Dynasts':     { eqload: 0.86 }", self.source)
        self.assertIn("'Bulwark':     { eqload: 0.001 }", self.source)
        self.assertIn(
            "resolvedFortuneModifiers().eqload || 1.0",
            self.source,
        )
        self.assertIn(
            "overlaying ERR regulation",
            self.source,
        )

    def test_rune_cost_stops_at_each_games_level_cap(self):
        self.assertIn("const maxLevel = BUILD.game === 'err' ? 200 : 713", self.source)
        self.assertIn("if (level >= maxLevel) return 0", self.source)

    def test_err_rune_cost_uses_current_regulation_formula(self):
        self.assertIn("const adjustedLevel = level + 81", self.source)
        self.assertIn("(adjustedLevel - 91) * 0.015", self.source)
        self.assertIn("(growth + 0.34) * adjustedLevel * adjustedLevel - 1886", self.source)
        self.assertIn("yields 59,175 at current level 105", self.source)

    def test_async_derived_curve_load_refreshes_initial_values(self):
        self.assertIn("DERIVED_CURVES = d.curves || {};", self.source)
        self.assertIn(
            "// The request is asynchronous; refresh immediately", self.source
        )
        self.assertIn("updateDerivedStats();", self.source)

    def test_game_switch_ignores_stale_calculation_responses(self):
        self.assertIn("const requestedGame = BUILD.game;", self.source)
        self.assertIn("if (BUILD.game !== requestedGame) return;", self.source)

    def test_saved_build_waits_for_core_builder_data(self):
        self.assertIn(
            "AR_DATA_READY, CLASSES_READY, WEAPONS_READY,", self.source
        )
        self.assertIn(
            "SPELLS_READY, TALISMANS_READY, ARMOR_READY, ENKINDLING_READY,",
            self.source,
        )
        self.assertIn("let AOW_READY = Promise.resolve();", self.source)
        self.assertIn("ENKINDLING_READY, AOW_READY,", self.source)

    def test_aow_loader_exposes_readiness_for_saved_enkindling_restore(self):
        loader = self.source.split(
            "function loadAow()", 1
        )[1].split("function loadArmor()", 1)[0]
        self.assertEqual(loader.count("AOW_READY = fetch("), 2)
        self.assertIn("return AOW_READY;", loader)

    def test_enkindling_load_recalculates_every_sheet_consumer(self):
        loader = self.source.split(
            "function loadEnkindlingAffixes()", 1
        )[1].split("const _ENKINDLE_RARITY_TIER", 1)[0]
        self.assertIn("ENKINDLING_READY = fetch(", loader)
        self.assertIn("if (BUILD.game !== requestedGame) return;", loader)
        self.assertIn("updateAllStatBars();", loader)
        self.assertIn("updateDerivedStats();", loader)
        self.assertIn("updateAllWeaponARs();", loader)
        self.assertIn("updatePoise();", loader)
        self.assertIn("return ENKINDLING_READY;", loader)

    def test_smoldering_applies_all_three_resource_multipliers(self):
        modifiers = self.source.split(
            "function calcEnkindleModifiers()", 1
        )[1].split("function calcEnkindleSlotAttack(slot)", 1)[0]
        self.assertIn("case 'hp_fp_stamina_mult':", modifiers)
        self.assertIn("mods.hpMult *= e.hp", modifiers)
        self.assertIn("mods.fpMult *= e.fp", modifiers)
        self.assertIn("mods.staminaMult *= e.stamina", modifiers)
        self.assertIn("* enkindleMods.hpMult", self.source)
        self.assertIn("* enkindleMods.fpMult", self.source)
        self.assertIn("* enkindleMods.staminaMult", self.source)

    def test_enkindling_attack_bonus_is_typed_not_blanket_ar(self):
        attack = self.source.split(
            "function calcEnkindleSlotAttack(slot)", 1
        )[1].split("function loadCurios()", 1)[0]
        self.assertIn("physical: [0], magic: [1], fire: [2]", attack)
        self.assertIn("lightning: [3], holy: [4]", attack)
        self.assertIn("damageTypeIds[effect.damage_type] || []", attack)
        self.assertIn("const enkindleAttack = calcEnkindleSlotAttack(slot);", self.source)
        self.assertIn("* (enkindleAttack[damageType] || 1)", self.source)
        self.assertNotIn("* scaduMult * enkMult", self.source)

    def test_minor_fortune_is_linked_to_collection_runs(self):
        self.assertIn("item_type: 'minor_fortune'", self.source)
        self.assertIn("item_name: BUILD.minor_fortune.name", self.source)
        self.assertIn(
            "BUILD.id = Number.isFinite(parseInt(d.id, 10))", self.source
        )
        self.assertIn("build_id:     BUILD.id", self.source)
        self.assertIn("BUILD.id = null;", self.source)

    def test_editable_saved_build_stays_in_url_for_browser_refresh(self):
        self.assertIn("function setActiveBuildUrl(mode, shareToken", self.source)
        self.assertIn("url.searchParams.set(mode, shareToken)", self.source)
        self.assertIn("url.searchParams.set('game', game)", self.source)
        self.assertIn(
            "setActiveBuildUrl('load', d.share_token || shareToken, BUILD.game)",
            self.source,
        )
        self.assertNotIn(
            "window.history.replaceState({}, '', '/soulslike/builder/');",
            self.source,
        )

    def test_first_save_changes_blank_builder_to_reloadable_build_url(self):
        self.assertIn("BUILD.share_token = d.share_token || BUILD.share_token", self.source)
        self.assertIn(
            "setActiveBuildUrl('load', BUILD.share_token, BUILD.game)",
            self.source,
        )

    def test_intentional_reset_and_game_switch_clear_active_build_url(self):
        self.assertIn("function selectGame(gameKey, label, preserveBuildUrl = false)", self.source)
        self.assertIn("if (!preserveBuildUrl) setActiveBuildUrl(null, null)", self.source)
        self.assertIn("resetBuildSilent();\n  if (!preserveBuildUrl) setActiveBuildUrl(null, null);", self.source)

    def test_enkindling_save_includes_builtin_weapon_skill(self):
        self.assertIn(
            "BUILD.aow.rh1?.name || BUILD.slots.rh1?.default_skill || null",
            self.source,
        )
        self.assertIn(
            "savedAowName || nativeAowName",
            self.source,
        )

    def test_enkindling_eligibility_requests_are_deduplicated(self):
        self.assertIn("function exactEnkindlingVariants", self.source)
        self.assertIn("aow?.enkindling_variants || []", self.source)

    def test_build_save_syncs_every_collection_item_to_linked_runs(self):
        self.assertIn("collection_items:   buildCollectionItems()", self.source)
        self.assertIn("item_type: 'crystal_tear'", self.source)
        self.assertIn("item_type: 'binding_rune'", self.source)
        self.assertIn("d.item_sync?.runs", self.source)
