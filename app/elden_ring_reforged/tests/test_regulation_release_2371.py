from django.test import SimpleTestCase

from app.questlog_web.er_err_regulation_release import (
    ARCHIVE_SHA256,
    CATEGORIES,
    RELEASE_ID,
    category_payload,
    release_manifest,
)
from app.questlog_web.er_err_site_release import RELEASE_ID as MAP_RELEASE_ID
from app.questlog_web.soulslike_database_release import (
    _err_builder_regulation,
    _soulslike_boss_combat,
    _soulslike_database_patch_history,
    _vanilla_builder_regulation,
)
from app.questlog_web.views_er_err_catalog import catalog_rows


class ErErrRegulationReleaseTests(SimpleTestCase):
    def setUp(self):
        catalog_rows.cache_clear()

    def test_complete_regulation_release_is_active_without_replacing_maps(self):
        receipt = release_manifest()
        self.assertEqual(receipt["release_id"], RELEASE_ID)
        self.assertEqual(receipt["archive_sha256"], ARCHIVE_SHA256)
        self.assertEqual(receipt["versions"], {"er": "1.17.3", "err": "2.3.8.1"})
        self.assertEqual(receipt["baseline_versions"]["err"], "2.3.7.1")
        self.assertEqual(receipt["game_releases"]["err"]["category_count"], 32)
        self.assertEqual(receipt["category_count"], 28)
        self.assertEqual(len(CATEGORIES), 28)
        self.assertEqual(
            MAP_RELEASE_ID, "er-25080141-err-2.3.6.3-complete-site-v7"
        )

    def test_er_projectile_delta_is_present_by_stable_id(self):
        row = next(
            row for row in category_payload("er", "bullet")["rows"]
            if row["id"] == 20003309
        )
        self.assertEqual(row["fields"]["atkId_Bullet"], 1)

    def test_builder_versions_and_rabbaths_cannon_are_current(self):
        self.assertEqual(
            _vanilla_builder_regulation()["regulation_version"], "1.17.3"
        )
        err = _err_builder_regulation()
        self.assertEqual(err["regulation_version"], "2.3.8.1")
        variant = next(
            variant
            for weapon in err["weapons"].values()
            for variant in weapon.values()
            if isinstance(variant, dict)
            if variant.get("regulation_id") == 44500000
        )
        self.assertEqual(variant["stamina_consumption_rate"], 1.125)

    def test_changed_err_boss_rows_use_current_hp_and_scaling(self):
        release = _soulslike_boss_combat()["games"]["err"]
        self.assertEqual(release["regulation_version"], "2.3.8.1")
        profiles = [
            profile for profile in release["bosses"].values()
            if profile.get("npc_param_id") in {46200062, 46200063, 46200952}
        ]
        # The complete encounter handoff consolidates the duplicate Astel
        # identities into the one active Grand Cloister profile.
        self.assertEqual(len(profiles), 1)
        self.assertEqual(profiles[0]["npc_param_id"], 46200063)
        self.assertTrue(all(profile["hp"] == 6766 for profile in profiles))
        for profile in profiles:
            scaling = profile.get("area_scaling") or {}
            if scaling.get("hp_multiplier") is not None:
                self.assertEqual(
                    scaling["area_scaled_hp"],
                    round(6766 * float(scaling["hp_multiplier"])),
                )

    def test_changed_gostoc_shop_rows_are_overlaid_by_source_id(self):
        rows = catalog_rows("err", "goods")
        acquisitions = {
            entry["source_id"]: entry
            for row in rows
            for entry in row.get("acquisitions") or []
            if entry.get("source_id") in {100010, 100011}
        }
        self.assertEqual(acquisitions[100010]["price"], 800)
        self.assertEqual(acquisitions[100011]["price"], 400)
        self.assertEqual(acquisitions[100011]["quantity"], 12)

    def test_patch_history_reports_the_active_versions(self):
        self.assertEqual(_soulslike_database_patch_history("err")["current"], "2.3.8.1")
        self.assertEqual(
            _soulslike_database_patch_history("elden_ring")["current"], "1.17.3"
        )
