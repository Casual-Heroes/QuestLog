from pathlib import Path

from django.test import SimpleTestCase

from app.questlog_web.views_pages import _sl_validate_equipment_refs


ROOT = Path(__file__).resolve().parent
BUILDER = ROOT / 'questlog_web/templates/questlog_web/soulslike_builder.html'
VIEWS = ROOT / 'questlog_web/views_pages.py'
R2_BUILDER = ROOT / 'remnant_2/templates/questlog_web/r2_builder.html'
CRIMSON_BUILDER = (
    ROOT / 'crimson_desert/templates/questlog_web/crimson_desert_builder.html'
)
NRFTW_BUILDER = ROOT / 'no_rest_for_the_wicked/static/questlog_web/nrftw_builder.js'
MS2_BUILDER = ROOT / 'mortal_shell_2/templates/questlog_web/mortal_shell_2_builder.html'
SHARE_PARTIAL = ROOT / 'questlog_web/templates/questlog_web/partials/unlisted_build_share.html'
MS2_BUILDS = ROOT / 'mortal_shell_2/mortal_shell_2_builds.py'
DEVICE_VAULT = ROOT / 'questlog_web/static/questlog_web/device_build_vault.js'
DEVICE_IMPORT = ROOT / 'questlog_web/static/questlog_web/device_build_import.js'
DEVICE_SHARE = ROOT / 'questlog_web/static/questlog_web/device_build_share.js'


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
        cls.ms2_builder = MS2_BUILDER.read_text(encoding='utf-8')
        cls.share_partial = SHARE_PARTIAL.read_text(encoding='utf-8')
        cls.device_vault = DEVICE_VAULT.read_text(encoding='utf-8')
        cls.device_import = DEVICE_IMPORT.read_text(encoding='utf-8')
        cls.device_share = DEVICE_SHARE.read_text(encoding='utf-8')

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

    def test_selected_equipment_cannot_silently_save_without_catalog_ids(self):
        self.assertIsNone(_sl_validate_equipment_refs({
            'rh1_weapon_id': 42,
            'equipment_refs': {
                'rh1': {'id': 42, 'name': 'Idus Sword'},
            },
        }))
        error = _sl_validate_equipment_refs({
            'helm_id': None,
            'equipment_refs': {
                'helm': {'id': None, 'name': 'Silver Grooved Helm'},
            },
        })
        self.assertIn('Silver Grooved Helm', error)
        self.assertIn('was not saved', error)
        self.assertIn('equipment_refs:', self.builder)
        self.assertIn('unsaveableEquipment', self.builder)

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
        self.assertIn('const durableState=()=>', self.crimson_builder)
        self.assertIn('durable.slots[slot]={id,tier:', self.crimson_builder)
        self.assertIn('This browser blocked the draft save.', self.crimson_builder)

    def test_anonymous_vault_is_private_bounded_and_recoverable(self):
        self.assertIn("private: true", self.device_vault)
        self.assertIn("is_public: false", self.device_vault)
        self.assertIn("const MAX_PER_GAME = 20", self.device_vault)
        self.assertIn("const MAX_RECORD_BYTES = 256 * 1024", self.device_vault)
        self.assertIn("exportFile, importFile", self.device_vault)

    def test_account_imports_are_private_and_remove_only_after_confirmation(self):
        self.assertIn("is_public: false", self.device_import)
        self.assertIn("device_local_import: true", self.device_import)
        self.assertIn("if (!await importRecord(record)) continue", self.device_import)
        self.assertIn("vault.remove(record.id, record.game)", self.device_import)
        self.assertIn("return response.ok && result.ok === true", self.device_import)

    def test_anonymous_shares_are_unlisted_game_scoped_and_validated(self):
        self.assertIn("const SCHEMA = 'questlog.unlisted-build.v1'", self.device_share)
        for game in ('elden_ring', 'err', 'nrftw', 'remnant_2', 'mortal_shell_2', 'crimson_desert'):
            self.assertIn(f"'{game}'", self.device_share)
        self.assertIn("url.hash = 'local-build=' + encoded", self.device_share)
        self.assertNotIn("fetch(", self.device_share)
        self.assertIn("requestedGame !== envelope.game", self.device_share)
        self.assertIn("['__proto__', 'prototype', 'constructor']", self.device_share)
        self.assertIn("const MAX_ENCODED_LENGTH = 12000", self.device_share)
        self.assertIn("data_version: version", self.device_share)
        self.assertIn("is_public: false", self.device_share)

    def test_every_supported_builder_exposes_unlisted_sharing(self):
        self.assertIn('nrftwBuilderDeviceSnapshot', self.builder)
        self.assertIn("createLink('remnant_2'", self.r2_builder)
        self.assertIn("createLink('mortal_shell_2'", self.ms2_builder)
        self.assertIn("createLink('crimson_desert'", self.crimson_builder)
        for template in (self.builder, self.r2_builder, self.ms2_builder, self.crimson_builder):
            self.assertIn('partials/unlisted_build_share.html', template)

    def test_saved_builders_expose_owner_delete_controls(self):
        self.assertIn('id="delete-current-build-button"', self.builder)
        self.assertIn("data-builder-action=\"delete-current-build\"", self.builder)
        self.assertIn('window.nrftwBuilderBuildId?.()', self.builder)
        self.assertIn('id="r2-delete-current-build"', self.r2_builder)
        self.assertIn('function deleteCurrentR2Build()', self.r2_builder)
        self.assertIn('id="ms2-delete-current-build"', self.builder)
        self.assertIn(
            '/api/soulslike/mortal-shell-2/builds/',
            self.ms2_builder,
        )

    def test_anonymous_share_copy_stays_private_and_never_overwrites(self):
        self.assertIn("device_local_import: true", self.builder)
        self.assertIn("is_public: false", self.builder)
        self.assertIn("data-builder-action=\"copy-shared-build\"", self.builder)
        self.assertIn("Unlisted read-only link copied.", self.builder)
        self.assertNotIn("unverified anonymous label", self.builder)
        self.assertIn("Name shown with the shared build", self.share_partial)

    def test_creator_name_is_entered_before_link_creation_and_stale_links_hide(self):
        creator = self.share_partial.index('id="unlisted-share-creator"')
        create_button = self.share_partial.index('id="unlisted-share-create"')
        self.assertLess(creator, create_button)
        self.assertIn(
            "addEventListener('input', invalidateUnlistedShareLink)",
            self.builder,
        )
        self.assertIn('function invalidateUnlistedShareLink()', self.builder)
        self.assertIn("if (output) output.value = '';", self.builder)
