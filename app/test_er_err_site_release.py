import hashlib
import json
from pathlib import Path
import tempfile
from unittest.mock import patch

from django.test import SimpleTestCase

from app.questlog_web import er_err_site_release as release
from app.questlog_web.views_pages import _er_map_catalog_url, _present_er_map_marker
from app.management.commands.import_er_err_site_release import Command as ImportCommand


class ErErrSiteReleaseTests(SimpleTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        content = b"RIFFtest-WEBP"
        asset = self.root / "elden_ring/icons/weapon/test.webp"
        asset.parent.mkdir(parents=True)
        asset.write_bytes(content)
        map_asset = self.root / "elden_ring/map/M00/preview.webp"
        map_asset.parent.mkdir(parents=True)
        map_asset.write_bytes(content)
        tile_asset = self.root / "elden_ring/map/M00/tiles/6/1/2.webp"
        tile_asset.parent.mkdir(parents=True)
        tile_asset.write_bytes(content)
        (self.root / "elden_ring/map.json").write_text(
            json.dumps({
                "layers": [{
                    "id": "lands_between", "image_key": "map/M00/preview.webp",
                    "preview_key": "map/M00/preview.webp",
                    "tile_key_prefix": "map/M00/tiles/6", "tile_cells": [[2, 1]],
                }],
                "markers": [{"id": "er:treasure:1"}],
            }),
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
                "map/M00/preview.webp": {
                    "path": "elden_ring/map/M00/preview.webp",
                    "bytes": len(content),
                    "sha256": hashlib.sha256(content).hexdigest(),
                    "mime": "image/webp",
                },
                "map/M00/tiles/6/1/2.webp": {
                    "path": "elden_ring/map/M00/tiles/6/1/2.webp",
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
            release.map_image_url("elden_ring", "map/M00/preview.webp"),
            "/api/soulslike/site-media/elden_ring/map/M00/preview.webp/",
        )
        self.assertEqual(release.map_image_url("elden_ring", "map/M00/missing.webp"), "")

    def test_map_payload_is_confined_to_release_root(self):
        payload = release.map_payload("elden_ring")
        self.assertEqual(payload["markers"][0]["id"], "er:treasure:1")
        self.assertEqual(
            payload["layers"][0]["tile_url_prefix"],
            "/api/soulslike/site-media/elden_ring/map/M00/tiles/6/",
        )
        self.assertEqual(release.map_payload("unknown"), {})

    def test_game_coordinates_are_aligned_to_display_canvas(self):
        self.assertEqual(
            ImportCommand._display_coordinates(3534.9, 4892.4),
            (4686.9, 5020.4),
        )


class ErErrSiteTemplateContractTests(SimpleTestCase):
    def test_database_and_builder_render_release_icons(self):
        database = Path("app/questlog_web/templates/questlog_web/soulslike_database.html").read_text()
        builder = Path("app/questlog_web/templates/questlog_web/soulslike_builder.html").read_text()
        world_map = Path("app/questlog_web/templates/questlog_web/er_err_world_map.html").read_text()
        dd2_map = Path("app/questlog_web/templates/questlog_web/game_wiki_map.html").read_text()
        self.assertIn("item.image_url", database)
        self.assertIn("weapon.image_url", builder)
        self.assertIn("item.image_url", builder)
        self.assertIn('id="er-image"', world_map)
        self.assertIn('id="er-tiles"', world_map)
        self.assertIn("layer.preview_url||layer.image_url", world_map)
        self.assertIn("layer.tile_url_prefix", world_map)
        self.assertIn("/api/soulslike/site-map/${game}/", world_map)
        self.assertIn('id="er-kinds"', world_map)
        self.assertIn("filter the markers you need", world_map)
        self.assertIn("verified in-game icon", world_map)
        self.assertIn("k.image_url", world_map)
        self.assertNotIn("meta.get(k)?.icon", world_map)
        self.assertIn('id="er-zoom"', world_map)
        self.assertIn('data-pan="center"', world_map)
        self.assertIn('id="er-copy"', world_map)
        self.assertNotIn("er-map-tile", world_map)
        self.assertNotIn("groups.find", world_map)
        self.assertNotIn("e.target.closest('.er-marker')", world_map)
        self.assertIn("lostpointercapture", world_map)
        self.assertIn("suppressClickUntil", world_map)
        for template, clear_id in (
            (world_map, 'id="er-search-clear"'),
            (dd2_map, 'id="dd2-search-clear"'),
        ):
            self.assertIn(clear_id, template)
            self.assertIn('aria-label="Clear map search"', template)
            self.assertIn("searchClear.onclick", template)

    def test_map_destinations_use_supported_database_surfaces(self):
        self.assertEqual(
            _er_map_catalog_url('elden_ring', 'weapon', 'Claymore'),
            '/soulslike/database/weapons/Claymore/?game=elden_ring',
        )
        self.assertEqual(
            _er_map_catalog_url('err', 'boss', 'Margit, the Fell Omen'),
            '/soulslike/database/elden-ring-reforged/?category=bosses&q=Margit%2C+the+Fell+Omen',
        )

    @patch('app.questlog_web.views_pages.item_icon_url')
    def test_map_marker_uses_item_art_and_links(self, icon_url):
        icon_url.return_value = '/media/claymore.webp'
        marker = _present_er_map_marker('elden_ring', {
            'id': 'treasure:1', 'layer': 'lands_between', 'x': 10, 'y': 20,
            'kind': 'weapon', 'label': 'Claymore',
            'loot': [{'category': 'weapon', 'name': 'Claymore', 'quantity': 1}],
        })
        self.assertEqual(marker['image_url'], '/media/claymore.webp')
        self.assertEqual(marker['loot'][0]['image_url'], '/media/claymore.webp')
        self.assertEqual(
            marker['url'], '/soulslike/database/weapons/Claymore/?game=elden_ring',
        )

    @patch('app.questlog_web.er_err_site_release.item_icon_url')
    def test_every_map_filter_uses_a_verified_item_representative(self, icon_url):
        icon_url.side_effect = lambda game, category, name: f'/{game}/{category}/{name}.webp'
        for kind in release.MAP_KIND_REPRESENTATIVES:
            self.assertTrue(release.map_kind_icon_url('elden_ring', kind))
            self.assertTrue(release.map_kind_icon_url('err', kind))
