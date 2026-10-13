import hashlib
import json
from pathlib import Path
import tempfile
from unittest.mock import patch

from django.test import SimpleTestCase

from app.questlog_web import er_err_site_release as release


class ErErrSiteReleaseTests(SimpleTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        content = b"RIFFtest-WEBP"
        asset = self.root / "elden_ring/icons/weapon/test.webp"
        asset.parent.mkdir(parents=True)
        asset.write_bytes(content)
        map_asset = self.root / "elden_ring/map/M00/full.webp"
        map_asset.parent.mkdir(parents=True)
        map_asset.write_bytes(content)
        (self.root / "elden_ring/map.json").write_text(
            json.dumps({"markers": [{"id": "er:treasure:1"}]}),
            encoding="utf-8",
        )
        manifest = {
            "status": "active", "release_id": release.RELEASE_ID,
            "archive_sha256": release.ARCHIVE_SHA256,
            "icons": {"elden_ring": {"weapon": {
                "claymore": {"key": "icons/weapon/test.webp"},
            }}},
            "assets": {"elden_ring": {
                "icons/weapon/test.webp": {
                    "path": "elden_ring/icons/weapon/test.webp",
                    "bytes": len(content),
                    "sha256": hashlib.sha256(content).hexdigest(),
                    "mime": "image/webp",
                },
                "map/M00/full.webp": {
                    "path": "elden_ring/map/M00/full.webp",
                    "bytes": len(content),
                    "sha256": hashlib.sha256(content).hexdigest(),
                    "mime": "image/webp",
                },
            }},
            "maps": {"elden_ring": {"payload": "elden_ring/map.json"}},
        }
        (self.root / "release.json").write_text(json.dumps(manifest), encoding="utf-8")
        self.root_patch = patch.object(release, "release_root", return_value=self.root)
        self.root_patch.start()
        release.clear_release_cache()

    def tearDown(self):
        release.clear_release_cache()
        self.root_patch.stop()
        self.temp.cleanup()

    def test_public_icon_uses_only_allowlisted_release_key(self):
        self.assertEqual(
            release.item_icon_url("elden_ring", "weapon", "Claymore"),
            "/api/soulslike/site-media/elden_ring/icons/weapon/test.webp/",
        )
        self.assertEqual(release.item_icon_url("elden_ring", "weapon", "Missing"), "")
        self.assertIsNone(release.public_asset("elden_ring", "../secret.webp"))

    def test_public_asset_rechecks_immutable_receipt(self):
        resolved = release.public_asset("elden_ring", "icons/weapon/test.webp")
        self.assertEqual(resolved[0], self.root / "elden_ring/icons/weapon/test.webp")
        resolved[0].write_bytes(b"changed")
        self.assertIsNone(release.public_asset("elden_ring", "icons/weapon/test.webp"))

    def test_complete_map_image_uses_only_allowlisted_asset(self):
        self.assertEqual(
            release.map_image_url("elden_ring", "map/M00/full.webp"),
            "/api/soulslike/site-media/elden_ring/map/M00/full.webp/",
        )
        self.assertEqual(release.map_image_url("elden_ring", "map/M00/missing.webp"), "")

    def test_map_payload_is_confined_to_release_root(self):
        self.assertEqual(release.map_payload("elden_ring")["markers"][0]["id"], "er:treasure:1")
        self.assertEqual(release.map_payload("unknown"), {})


class ErErrSiteTemplateContractTests(SimpleTestCase):
    def test_database_and_builder_render_release_icons(self):
        database = Path("app/questlog_web/templates/questlog_web/soulslike_database.html").read_text()
        builder = Path("app/questlog_web/templates/questlog_web/soulslike_builder.html").read_text()
        world_map = Path("app/questlog_web/templates/questlog_web/er_err_world_map.html").read_text()
        self.assertIn("item.image_url", database)
        self.assertIn("weapon.image_url", builder)
        self.assertIn("item.image_url", builder)
        self.assertIn('id="er-image"', world_map)
        self.assertIn("layer.preview_url||layer.image_url", world_map)
        self.assertIn("/api/soulslike/site-map/${game}/", world_map)
        self.assertIn('id="er-kinds"', world_map)
        self.assertIn("filter the markers you need", world_map)
        self.assertIn('id="er-zoom"', world_map)
        self.assertIn('data-pan="center"', world_map)
        self.assertIn('id="er-copy"', world_map)
        self.assertNotIn("er-map-tile", world_map)
