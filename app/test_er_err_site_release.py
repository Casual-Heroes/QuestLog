import hashlib
import json
from pathlib import Path
import tempfile
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase

from app.questlog_web import er_err_site_release as release
from app.questlog_web.soulslike_database_release import (
    _weapon_acquisition_source_label,
)
from app.questlog_web.views_pages import (
    _er_map_catalog_url,
    _present_er_map_marker,
    api_er_err_map,
)
from app.management.commands.import_er_err_site_release import Command as ImportCommand
from app.management.commands.import_err_piece_markers import (
    _is_exact_world_coordinate, _underground_coordinates,
)


class ErErrSiteReleaseTests(SimpleTestCase):
    def test_weapon_acquisition_source_labels_preserve_enemy_drops(self):
        self.assertEqual(
            _weapon_acquisition_source_label('enemy_drop'), 'Enemy drop',
        )
        self.assertEqual(
            _weapon_acquisition_source_label('map_pickup'), 'Map pickup',
        )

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
            "icons": {"elden_ring": {
                "weapon": {
                    "claymore": {"key": "icons/weapon/test.webp"},
                },
                "spell": {
                    "gurranq's beast claw": {
                        "key": "icons/weapon/test.webp",
                    },
                },
            }},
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

    def test_spell_icon_uses_explicit_legacy_name_alias(self):
        self.assertEqual(
            release.item_icon_url(
                "elden_ring", "spell", "Gurrang's Beast Claw",
            ),
            "/api/soulslike/site-media/elden_ring/icons/weapon/test.webp/",
        )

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

    def test_only_direct_piece_coordinates_are_world_map_markers(self):
        self.assertTrue(_is_exact_world_coordinate({
            "projection": "direct_256_grid", "tile_set": "M00",
        }))
        self.assertTrue(_is_exact_world_coordinate({
            "projection": "direct_256_grid", "tile_set": "M10",
        }))
        self.assertFalse(_is_exact_world_coordinate({
            "projection": "legacy_anchor_path_to_256_grid", "tile_set": "M00",
        }))
        self.assertFalse(_is_exact_world_coordinate(None))
        self.assertEqual(
            _underground_coordinates({
                "map_id": "m12_02_00_00",
                "local_xyz": [1000, -600, 1200],
            }),
            (4840.0, 6992.0),
        )
        self.assertIsNone(_underground_coordinates({
            "map_id": "m11_00_00_00", "local_xyz": [0, 0, 0],
        }))
        self.assertIn(
            "err:rune_piece:m60_53_39_00:AEG099_821_9000:1106",
            release.ERR_PIECE_EXCLUDED_INVALID_WORLD_MARKERS,
        )
        self.assertEqual(
            len(release.ERR_PIECE_EXCLUDED_INVALID_WORLD_MARKERS), 47,
        )

    def test_map_marker_deduplication_prefers_extracted_evidence(self):
        markers = release._deduplicate_map_markers([
            {
                'id': 'reference:i1109', 'layer': 'lands_between',
                'x': 1958.1, 'y': 3755.4, 'kind': 'weapon',
                'kinds': ['weapon'], 'label': 'Sword of Night and Flame',
                'description': 'Treasure', 'loot': [], 'source': 'reference',
            },
            {
                'id': 'er:treasure:2168', 'layer': 'lands_between',
                'x': 1958.123, 'y': 3755.407, 'kind': 'weapon',
                'kinds': ['weapon'], 'label': 'Sword of Night and Flame',
                'loot': [{'id': 'er:weapon:2140000',
                          'name': 'Sword of Night and Flame',
                          'category': 'weapon', 'quantity': 1}],
                'lot_id': 1035500900, 'source': 'handoff',
            },
        ])
        self.assertEqual(len(markers), 1)
        self.assertEqual(markers[0]['id'], 'er:treasure:2168')
        self.assertEqual(markers[0]['lot_id'], 1035500900)
        self.assertEqual(markers[0]['description'], 'Treasure')
        self.assertEqual(len(markers[0]['loot']), 1)

    def test_map_marker_deduplication_keeps_distinct_locations(self):
        shared = {
            'layer': 'lands_between', 'kind': 'item', 'kinds': ['item'],
            'label': 'Golden Seed', 'loot': [], 'source': 'handoff',
        }
        markers = release._deduplicate_map_markers([
            {**shared, 'id': 'one', 'x': 100, 'y': 100},
            {**shared, 'id': 'two', 'x': 101, 'y': 100},
        ])
        self.assertEqual([marker['id'] for marker in markers], ['one', 'two'])

    def test_piece_marker_deduplication_preserves_stacked_pickups(self):
        shared = {
            'layer': 'lands_between', 'kind': 'rune_piece',
            'kinds': ['rune_piece'], 'label': 'Rune Piece', 'loot': [],
            'source': 'msb_asset_pickup',
        }
        markers = release._deduplicate_map_markers([
            {**shared, 'id': 'piece:one', 'x': 100, 'y': 100},
            {**shared, 'id': 'piece:two', 'x': 100.1, 'y': 100.1},
        ])
        self.assertEqual(
            [marker['id'] for marker in markers], ['piece:one', 'piece:two'],
        )

    def test_shadow_blessing_pickups_receive_dedicated_filters(self):
        payload = {
            'kinds': [{'id': 'item', 'label': 'Other Loot', 'count': 2}],
            'markers': [
                {
                    'id': 'scadu', 'layer': 'shadow_realm', 'kind': 'item',
                    'kinds': ['item'], 'label': 'Scadutree Fragment',
                    'loot': [{'name': 'Scadutree Fragment'}],
                },
                {
                    'id': 'ash', 'layer': 'shadow_realm', 'kind': 'item',
                    'kinds': ['item'], 'label': 'Revered Spirit Ash',
                    'loot': [{'name': 'Revered Spirit Ash'}],
                },
            ],
        }

        release._promote_blessing_markers(payload)

        self.assertEqual(
            [row['kind'] for row in payload['markers']],
            ['scadutree_fragment', 'revered_spirit_ash'],
        )
        self.assertTrue(
            {'scadutree_fragment', 'revered_spirit_ash'}
            <= {row['id'] for row in payload['kinds']},
        )

    def test_map_marker_deduplication_merges_categories(self):
        markers = release._deduplicate_map_markers([
            {
                'id': 'boss', 'layer': 'lands_between', 'x': 10, 'y': 10,
                'kind': 'boss', 'kinds': ['boss'], 'label': 'Shared Enemy',
                'loot': [], 'source': 'reference',
            },
            {
                'id': 'npc', 'layer': 'lands_between', 'x': 10, 'y': 10,
                'kind': 'npc', 'kinds': ['npc'], 'label': 'Shared Enemy',
                'loot': [], 'source': 'reference',
            },
        ])
        self.assertEqual(len(markers), 1)
        self.assertEqual(markers[0]['kinds'], ['boss', 'npc'])


class ErErrSiteTemplateContractTests(SimpleTestCase):
    def test_marker_focus_bypasses_stale_viewport_and_recenters_once(self):
        template = Path(
            'app/questlog_web/templates/questlog_web/er_err_world_map.html'
        ).read_text()
        self.assertIn("if(markerId)q.set('marker',markerId)", template)
        self.assertIn('state.x=target.x;state.y=target.y', template)
        self.assertIn('focusPending=false', template)

    def test_name_search_returns_exact_marker_from_another_layer(self):
        payload = {
            'canvas': 10496,
            'layers': [
                {'id': 'lands_between'},
                {'id': 'shadow_realm'},
            ],
            'kinds': [{'id': 'talisman'}],
            'markers': [{
                'id': 'err:treasure:3733',
                'layer': 'shadow_realm',
                'x': 4936.843,
                'y': 5982.386,
                'kind': 'talisman',
                'kinds': ['talisman'],
                'label': 'Blade of Mercy',
                'loot': [{
                    'name': 'Blade of Mercy',
                    'category': 'talisman',
                }],
            }],
        }
        request = RequestFactory().get('/api/soulslike/site-map/err/', {
            'q': 'blade of mercy',
            'kinds': 'talisman',
        })
        with patch(
            'app.questlog_web.views_pages._er_map_payload_with_quests',
            return_value=payload,
        ):
            response = api_er_err_map(request, 'err')
        result = json.loads(response.content)
        self.assertEqual(len(result['markers']), 1)
        self.assertEqual(result['markers'][0]['id'], 'err:treasure:3733')
        self.assertEqual(result['markers'][0]['layer'], 'shadow_realm')

    def test_search_only_acquisitions_stay_hidden_until_requested(self):
        payload = {
            'canvas': 10496,
            'layers': [{'id': 'lands_between'}],
            'kinds': [{'id': 'weapon'}],
            'markers': [{
                'id': 'err:enemy-drop:duelist',
                'layer': 'lands_between', 'x': 4991.014, 'y': 5793.683,
                'kind': 'weapon', 'kinds': ['weapon'],
                'label': 'Duelist Greataxe', 'search_only': True,
                'loot': [{'name': 'Duelist Greataxe', 'category': 'weapon'}],
            }],
        }
        with patch(
            'app.questlog_web.views_pages._er_map_payload_with_quests',
            return_value=payload,
        ):
            ordinary = api_er_err_map(
                RequestFactory().get('/api/soulslike/site-map/err/'), 'err',
            )
            searched = api_er_err_map(
                RequestFactory().get('/api/soulslike/site-map/err/', {
                    'q': 'Duelist Greataxe', 'kinds': 'weapon',
                }),
                'err',
            )
            focused = api_er_err_map(
                RequestFactory().get('/api/soulslike/site-map/err/', {
                    'marker': 'err:enemy-drop:duelist', 'kinds': 'weapon',
                }),
                'err',
            )
        self.assertEqual(json.loads(ordinary.content)['markers'], [])
        self.assertEqual(
            [row['id'] for row in json.loads(searched.content)['markers']],
            ['err:enemy-drop:duelist'],
        )
        self.assertEqual(
            [row['id'] for row in json.loads(focused.content)['markers']],
            ['err:enemy-drop:duelist'],
        )

    def test_shared_map_switcher_uses_readable_dark_options(self):
        switcher = Path(
            "app/questlog_web/templates/questlog_web/_map_game_switcher.html"
        ).read_text()
        self.assertIn("color-scheme: dark", switcher)
        self.assertIn(".questlog-map-game-select option", switcher)
        self.assertIn("background-color: #0d0f0c", switcher)
        self.assertIn("color: #fff", switcher)

    def test_piece_filters_switch_to_their_map_layer(self):
        world_map = Path(
            "app/questlog_web/templates/questlog_web/er_err_world_map.html"
        ).read_text()
        self.assertIn(
            "markerHomeLayers={ember_piece:'shadow_realm',scadutree_fragment:'shadow_realm',revered_spirit_ash:'shadow_realm'}",
            world_map,
        )
        self.assertIn(
            "state.layer=requestedLayer;els.layer.value=requestedLayer",
            world_map,
        )
        self.assertIn(
            "requested.length===1&&layers.has(markerHomeLayers[requested[0]])",
            world_map,
        )
        self.assertIn('id="er-show-all"', world_map)
        self.assertIn('id="er-hide-all"', world_map)
        self.assertIn("$('er-show-all').onclick=()=>setAllKinds(true)", world_map)
        self.assertIn("$('er-hide-all').onclick=()=>setAllKinds(false)", world_map)
        self.assertIn("$('er-find').onclick=findMarker", world_map)
        self.assertIn("state.layer=target.layer", world_map)
        self.assertIn("Searching all map areas", world_map)

    def test_database_and_builder_render_release_icons(self):
        database = Path("app/questlog_web/templates/questlog_web/soulslike_database.html").read_text()
        builder = Path("app/questlog_web/templates/questlog_web/soulslike_builder.html").read_text()
        world_map = Path("app/questlog_web/templates/questlog_web/er_err_world_map.html").read_text()
        dd2_map = Path("app/dragons_dogma_2/templates/questlog_web/game_wiki_map.html").read_text()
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
        self.assertIn("e.target.closest('.er-marker,.er-popup')", world_map)
        self.assertIn("lostpointercapture", world_map)
        self.assertIn("suppressClickUntil", world_map)
        self.assertIn('id="er-popup"', world_map)
        self.assertIn('id="er-popup-link"', world_map)
        self.assertIn('View full details', world_map)
        self.assertIn('else openPopup(first)', world_map)
        self.assertIn("popupFact('Location',row.location)", world_map)
        self.assertIn("popupFact('How to get it',row.how_to_get)", world_map)
        self.assertIn(
            "scadutree_fragment:'shadow_realm',revered_spirit_ash:'shadow_realm'",
            world_map,
        )
        self.assertIn("state.layer=requestedLayer;els.layer.value=requestedLayer", world_map)
        weapon_detail = Path(
            "app/questlog_web/templates/questlog_web/soulslike_weapon_detail.html"
        ).read_text()
        self.assertIn('How to get this weapon', weapon_detail)
        self.assertIn('{{ source.description }}', weapon_detail)
        self.assertIn('Show on map', weapon_detail)
        self.assertNotIn('Verified acquisition', weapon_detail)
        self.assertNotIn('Regulation-backed acquisition', weapon_detail)
        self.assertNotIn('Item-lot weights are retained', weapon_detail)
        database = Path(
            "app/questlog_web/templates/questlog_web/soulslike_database.html"
        ).read_text()
        catalog_scope = database.index(
            "{% if database_category != 'overview' and database_category != 'patches'"
        )
        helper = database.index('const itemIdentity =', catalog_scope)
        first_use = database.index('itemIdentity(item,', helper)
        self.assertLess(helper, first_use)
        self.assertEqual(database.count('const itemIdentity ='), 1)
        for category in ('weapons', 'armor', 'talismans', 'spells', 'ashes'):
            self.assertIn(f"if (category === '{category}')", database)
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
            '/soulslike/database/elden-ring-reforged/?category=bosses&view=detailed&q=Margit%2C+the+Fell+Omen',
        )

        boss = _present_er_map_marker('err', {
            'kind': 'boss',
            'label': 'Mohg, the Omen — Leyndell, Royal Capital',
            'boss_key': 'Mohg, the Omen (Leyndell, Royal Capital)',
            'url': '/soulslike/database/elden-ring-reforged/?category=bosses',
            'loot': [],
        })
        self.assertEqual(
            boss['url'],
            '/soulslike/database/bosses/Mohg%2C%20the%20Omen%20%28Leyndell%2C%20Royal%20Capital%29/?game=err',
        )

        rune_piece = _present_er_map_marker('err', {
            'kind': 'item', 'label': 'Rune Piece pickup',
            'loot': [{
                'category': 'rune_piece', 'name': 'Rune Piece', 'quantity': 1,
            }],
        })
        self.assertEqual(
            rune_piece['url'],
            '/soulslike/database/elden-ring-reforged/goods/goods-800010-rune-piece/',
        )

    def test_err_flamelost_weapons_are_anchored_to_verified_interior_entrance(self):
        markers = release.ERR_INTERIOR_ENTRANCE_MARKERS
        self.assertEqual(
            {marker['label'] for marker in markers},
            {
                'Stoneshield Claws',
                'Flamelost War Sword',
                'Flamelost War Spear',
                'Flamelost Greatblades',
            },
        )
        for marker in markers[1:]:
            self.assertEqual(marker['layer'], 'lands_between')
            self.assertEqual((marker['x'], marker['y']), (2407.1, 2778.2))
            self.assertEqual(marker['kind'], 'weapon')
            self.assertEqual(marker['acquisition_source_type'], 'enemy_drop')
            self.assertIn('Serpentine Depths', marker['description'])
            self.assertIn('Seethewater Cave', marker['description'])

    @patch('app.questlog_web.er_err_site_release.map_payload')
    def test_flamelost_database_acquisition_is_presented_as_enemy_drop(self, payload):
        marker = next(
            marker for marker in release.ERR_INTERIOR_ENTRANCE_MARKERS
            if marker['label'] == 'Flamelost War Sword'
        )
        payload.return_value = {'markers': [marker]}
        rows = release.map_item_acquisitions(
            'err', 'weapon', 'Flamelost War Sword',
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['source_type'], 'enemy_drop')
        self.assertEqual(
            rows[0]['label'],
            'Flamelost Knight spirit · Serpentine Depths',
        )
        self.assertIn('Seethewater Cave', rows[0]['description'])
        self.assertIn('Flamelost Knight spirit', rows[0]['description'])

    @patch('app.questlog_web.er_err_site_release.release_manifest')
    def test_err_map_payload_adds_flamelost_markers_once(self, manifest):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture = root / 'err-map.json'
            fixture.write_text(json.dumps({
                'game': 'err', 'canvas': 10496, 'layers': [],
                'kinds': [{'id': 'weapon', 'count': 7}], 'markers': [],
            }))
            manifest.return_value = {
                'maps': {'err': {'payload': 'err-map.json'}},
                'icons': {}, 'assets': {},
            }
            with patch.object(release, 'release_root', return_value=root):
                with patch.object(
                    release, '_err_map_acquisition_supplement',
                    return_value={},
                ), patch.object(
                    release, '_err_armor_acquisition_supplement',
                    return_value={},
                ), patch.object(
                    release, 'armor_world_markers',
                    return_value=(),
                ), patch.object(
                    release, 'talisman_world_markers',
                    return_value=(),
                ), patch.object(
                    release, '_err_map_evidence_update',
                    return_value={},
                ), patch.multiple(
                    release,
                    # This fixture tests only interior entrance markers; real
                    # installed map/catalog supplements must not enter it.
                    err_piece_markers=lambda: (),
                    _err_world_boss_markers_from_evidence=lambda: (),
                    _err_replacement_boss_markers=lambda markers: (),
                    weapon_world_markers=lambda game: (),
                    _item_record_patch_markers=lambda game, markers: (),
                ):
                    release.map_payload.cache_clear()
                    payload = release.map_payload('err')
                self.assertEqual(payload['kinds'][0]['count'], 4)
                self.assertEqual(
                    [row['label'] for row in payload['markers']],
                    [row['label'] for row in release.ERR_INTERIOR_ENTRANCE_MARKERS],
                )
                self.assertIs(payload, release.map_payload('err'))
        release.map_payload.cache_clear()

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

    def test_piece_markers_link_to_the_err_goods_catalog(self):
        self.assertEqual(
            _er_map_catalog_url('err', 'rune_piece', 'Rune Piece'),
            '/soulslike/database/elden-ring-reforged/goods/goods-800010-rune-piece/',
        )
        self.assertEqual(
            _er_map_catalog_url('err', 'ember_piece', 'Ember Piece'),
            '/soulslike/database/elden-ring-reforged/goods/goods-850010-ember-piece/',
        )
        self.assertEqual(
            _er_map_catalog_url(
                'err', 'scadutree_fragment', 'Scadutree Fragment',
            ),
            '/soulslike/database/elden-ring-reforged/goods/goods-2010000-scadutree-fragment/',
        )
        self.assertEqual(
            _er_map_catalog_url(
                'err', 'revered_spirit_ash', 'Revered Spirit Ash',
            ),
            '/soulslike/database/elden-ring-reforged/goods/goods-2010100-revered-spirit-ash/',
        )
