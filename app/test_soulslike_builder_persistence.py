from pathlib import Path

from django.test import SimpleTestCase


ROOT = Path(__file__).resolve().parent
BUILDER = ROOT / 'questlog_web/templates/questlog_web/soulslike_builder.html'
VIEWS = ROOT / 'questlog_web/views_pages.py'
R2_BUILDER = ROOT / 'questlog_web/templates/questlog_web/r2_builder.html'
CRIMSON_BUILDER = (
    ROOT / 'questlog_web/templates/questlog_web/crimson_desert_builder.html'
)
NRFTW_BUILDER = ROOT / 'questlog_web/static/questlog_web/nrftw_builder.js'
MS2_BUILDS = ROOT / 'questlog_web/mortal_shell_2_builds.py'


class SoulslikeBuilderPersistenceTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.builder = BUILDER.read_text(encoding='utf-8')
        cls.views = VIEWS.read_text(encoding='utf-8')
        cls.r2_builder = R2_BUILDER.read_text(encoding='utf-8')
        cls.crimson_builder = CRIMSON_BUILDER.read_text(encoding='utf-8')
        cls.nrftw_builder = NRFTW_BUILDER.read_text(encoding='utf-8')
        cls.ms2_builds = MS2_BUILDS.read_text(encoding='utf-8')

    def test_infusable_err_weapon_does_not_treat_choice_list_as_fixed(self):
        helper = self.builder.split(
            'function getFixedWeaponAffinities(weapon)', 1
        )[1].split('function renderWeaponAffinityRow', 1)[0]
        self.assertIn("weapon.is_infusable !== false", helper)
        self.assertIn("d.weapons?.[slot + '_affinity']", self.builder)

    def test_every_weapon_slot_round_trips_affinity_and_upgrade(self):
        for slot in ('rh1', 'rh2', 'rh3', 'lh1', 'lh2', 'lh3'):
            with self.subTest(slot=slot):
                self.assertIn(
                    f'{slot}_affinity: BUILD.slots.{slot}?.equippedAffinity',
                    self.builder,
                )
                self.assertIn(
                    f"'{slot}aff': sanitize_text(str(data.get('{slot}_affinity')",
                    self.views,
                )
                self.assertIn(
                    f"'{slot}_affinity': row.get('{slot}_affinity')",
                    self.views,
                )

        self.assertIn('weapon_upgrade_levels: Object.fromEntries(', self.builder)
        self.assertIn("d.weapon_upgrade_levels?.[slot]", self.builder)

    def test_other_builders_keep_complete_state_and_report_save_failures(self):
        for field in (
            'archetypes', 'archetype_levels', 'skills', 'armor', 'weapons',
            'rings', 'amulet', 'relic', 'fragments', 'traits', 'context',
            'prism', 'damage_effects',
        ):
            self.assertIn(f'{field}:', self.r2_builder)
        self.assertIn("window.alert(error && error.message", self.r2_builder)
        self.assertIn(
            "payload:{sets:state.sets, armor:state.armor, "
            "armor_levels:state.armorLevels",
            self.nrftw_builder,
        )
        for field in (
            'shell_id', 'seal_id', 'character_level', 'shell_upgrade_levels',
            'primary_weapon_id', 'primary_tarstone_ids',
            'sidearm_weapon_id', 'sidearm_tarstone_ids',
            'support_tarstone_ids', 'permanent_pickup_owned_counts',
            'permanent_pickup_found_counts', 'active_permanent_pickup_id',
            'passive_permanent_pickup_id',
        ):
            self.assertIn(f'"{field}"', self.ms2_builds)

    def test_crimson_desert_uses_compact_durable_state_and_visible_failure(self):
        self.assertIn('const durableState=', self.crimson_builder)
        self.assertIn('durableState.slots[slot]={id,tier:', self.crimson_builder)
        self.assertIn('This browser blocked the draft save.', self.crimson_builder)
