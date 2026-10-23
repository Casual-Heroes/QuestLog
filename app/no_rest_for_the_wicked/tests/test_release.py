import hashlib
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase, override_settings
from django.core.management.base import CommandError
from django.urls import reverse

from app.no_rest_for_the_wicked.management.commands.import_nrftw_release import (
    _archive_root_prefix,
    _validate_gem_effect_joins,
)

from app.no_rest_for_the_wicked.releases import (
    _load_dataset_cached,
    active_artifact,
    active_release,
    installed_releases,
    load_dataset,
    release_lifecycle,
    nrftw_boss_registry,
)
from app.no_rest_for_the_wicked.views import (
    _boss_groups,
    _canonical_runes,
    _clean_objective_text,
    _collapse_player_variants,
    _compare_build_payloads,
    _default_runes_for_item,
    _gameplay_facts,
    _item_back_link,
    _recipe_outputs,
    _gathering_material_rows,
    _gem_socket_capacity,
    _gem_effects,
    _gem_effect_calculation,
    _equipment_rarity,
    _equipment_rarity_rules,
    _present_combat_profile,
    _present_entity,
    _present_gem,
    _present_resolved_loot,
    _present_system_record,
    _region_rows,
    _revision_summary,
    _revision_status,
    _nrftw_build_payload,
    api_nrftw_builder_catalog,
    api_nrftw_weapon_progression,
)
from app.questlog_web.views_pages import api_sl_boss_registry
from app.questlog_web.views_soulslike import _session_boss_rows


class NrftwReleaseTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.temp_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_directory.name)
        self.release_id = 'test-release'
        self.release_directory = self.root / 'releases' / self.release_id
        (self.release_directory / 'datasets').mkdir(parents=True)
        self.settings_override = override_settings(
            NRFTW_RELEASE_ROOT=str(self.root)
        )
        self.settings_override.enable()
        _load_dataset_cached.cache_clear()

    def test_revision_lifecycle_keeps_only_newest_current(self):
        statuses = [
            _revision_status(index, 4)['key'] for index in range(4)
        ]

        self.assertEqual(
            statuses, ['archived', 'archived', 'outdated', 'current']
        )
        self.assertEqual(_revision_status(0, 1)['key'], 'current')
        self.assertEqual(
            _revision_status(0, 1, manually_archived=True)['key'],
            'archived',
        )

    @patch('app.no_rest_for_the_wicked.views.load_release_dataset')
    def test_revision_summary_matches_er_history_card_fields(self, load_data):
        load_data.return_value = {'items': [
            {'id': '10', 'presentation': {'name': 'Mayhem'}},
            {'id': '20', 'presentation': {'name': 'Wooden Shield'}},
            {'id': '30', 'presentation': {'name': 'Azure Blade'}},
        ]}

        summary = _revision_summary({
            'character': {'level': 30},
            'sets': [
                {'weapon': '10', 'offhand': '20'},
                {'weapon': '30', 'offhand': ''},
            ],
        }, 'fixture-release')

        self.assertEqual(summary, {
            'level': 30,
            'class_name': 'Coming with 1.0',
            'weapon_set_1': 'Mayhem / Wooden Shield',
            'weapon_set_2': 'Azure Blade',
        })

    def tearDown(self):
        _load_dataset_cached.cache_clear()
        self.settings_override.disable()
        self.temp_directory.cleanup()

    def _write_release(self, content, filename='nrftw-catalog.json'):
        digest = hashlib.sha256(content).hexdigest()
        (self.release_directory / 'datasets' / 'nrftw-catalog.json').write_bytes(
            content
        )
        metadata = {
            'release_id': self.release_id,
            'datasets': {
                'nrftw_items': {
                    'filename': filename,
                    'bytes': len(content),
                    'sha256': digest,
                    'revision': digest,
                },
            },
        }
        (self.release_directory / 'release.json').write_text(
            json.dumps(metadata), encoding='utf-8'
        )
        (self.root / 'active.json').write_text(
            json.dumps({'release_id': self.release_id}), encoding='utf-8'
        )
        return digest

    def test_exact_verified_dataset_bytes_are_loaded(self):
        content = json.dumps({
            'schema_version': 1,
            'dataset': 'nrftw_items',
            'items': [{'id': '3203039669243719294'}],
        }, separators=(',', ':')).encode('utf-8')
        digest = self._write_release(content)

        metadata, exact_bytes = active_artifact('nrftw_items')

        self.assertEqual(exact_bytes, content)
        self.assertEqual(metadata['revision'], digest)
        self.assertEqual(load_dataset('nrftw_items')['items'][0]['id'],
                         '3203039669243719294')

    def test_importer_accepts_one_release_directory_wrapper(self):
        self.assertEqual(_archive_root_prefix([
            'site-release/manifest.json',
            'site-release/datasets/nrftw-catalog.json',
        ]), 'site-release/')
        self.assertEqual(_archive_root_prefix([
            'manifest.json', 'datasets/nrftw-catalog.json',
        ]), '')
        with self.assertRaises(CommandError):
            _archive_root_prefix([
                'site-release/manifest.json',
                'unrelated/file.json',
            ])

    def test_tampered_dataset_fails_closed(self):
        original = b'{"schema_version":1,"dataset":"nrftw_items","items":[]}'
        self._write_release(original)
        (self.release_directory / 'datasets' / 'nrftw-catalog.json').write_bytes(
            b'{"schema_version":1,"dataset":"nrftw_items","items":[1]}'
        )

        self.assertIsNone(load_dataset('nrftw_items'))

    def test_unexpected_artifact_filename_is_rejected(self):
        content = b'{"schema_version":1,"dataset":"nrftw_items","items":[]}'
        self._write_release(content, filename='../outside.json')

        self.assertIsNone(active_artifact('nrftw_items'))
        self.assertIsNone(load_dataset('nrftw_items'))

    def test_active_pointer_cannot_escape_release_directory(self):
        (self.root / 'active.json').write_text(
            json.dumps({'release_id': '../../outside'}), encoding='utf-8'
        )

        self.assertIsNone(active_release())

    def test_known_build_is_classified_as_early_access_not_1_0(self):
        content = b'{"schema_version":1,"dataset":"nrftw_items","items":[]}'
        self._write_release(content)
        metadata_path = self.release_directory / 'release.json'
        metadata = json.loads(metadata_path.read_text(encoding='utf-8'))
        metadata['steam_build_id'] = '22928553'
        metadata_path.write_text(json.dumps(metadata), encoding='utf-8')

        release = active_release()

        self.assertEqual(release['release_channel'], 'early_access')
        self.assertEqual(release['release_label'], 'Early Access snapshot')
        self.assertEqual(release['provenance_status'], 'incomplete')

    def test_patch_lifecycle_keeps_only_previous_patch_outdated(self):
        for position, build_id in enumerate(('100', '200', '300'), start=1):
            release_id = f'{build_id}-fixture'
            directory = self.root / 'releases' / release_id
            directory.mkdir(parents=True, exist_ok=True)
            (directory / 'release.json').write_text(json.dumps({
                'release_id': release_id,
                'steam_build_id': build_id,
                'activated_at': f'2026-08-0{position}T00:00:00+00:00',
                'datasets': {},
            }), encoding='utf-8')
        (self.root / 'active.json').write_text(json.dumps({
            'release_id': '300-fixture',
        }), encoding='utf-8')

        self.assertEqual(
            [row['steam_build_id'] for row in installed_releases()],
            ['300', '200', '100'],
        )
        self.assertEqual(release_lifecycle('300-fixture'), 'current')
        self.assertEqual(release_lifecycle('200-fixture'), 'outdated')
        self.assertEqual(release_lifecycle('100-fixture'), 'archived')
        self.assertEqual(
            release_lifecycle('300-fixture', manually_archived=True),
            'archived',
        )

    def test_builder_catalog_exposes_minimal_version_pinned_data(self):
        items = [
            {
                'id': '100', 'category': 'weapon',
                'presentation': {'name': {'locales': {'en': 'Test Sword'}}},
                'weapon': {'class': 'straight_sword', 'hand_type': 'one_handed_melee'},
                'item_types': {'WeaponType': 5},
                'crafting_stations': ['anvil'],
                'gameplay': {
                    'Class': 5,
                    'BakedCompatibleActions': [{'Id': {'Value': 55}}],
                    'CraftingIngredients': [{
                        'RequiredItem': {'Id': {'Value': 900}},
                        'RequiredItemCount': 8,
                    }],
                },
            },
            {
                'id': '101', 'category': 'weapon',
                'presentation': {'name': {'locales': {'en': 'Unarmed'}}},
                'weapon': {'class': 'unarmed', 'hand_type': 'one_handed_melee'},
                'item_types': {'WeaponType': 0},
                'gameplay': {'Class': 0},
            },
            {
                'id': '200', 'category': 'shield',
                'presentation': {'name': {'locales': {'en': 'Test Shield'}}},
                'item_types': {'ShieldType': 31},
            },
            {
                'id': '500', 'category': 'armor',
                'presentation': {'name': {'locales': {'en': 'Test Helm'}}},
                'item_types': {'ArmourType': 1, 'MaterialType': 2},
                'crafting_stations': ['sewing_table'],
                'gameplay': {
                    'DropLevel': 11,
                    'CraftingIngredients': [{
                        'RequiredItem': {'Id': {'Value': 900}},
                        'RequiredItemCount': 3,
                    }],
                },
            },
            {
                'id': '600', 'category': 'trinket',
                'presentation': {'name': {'locales': {'en': 'Test Ring'}}},
                'item_types': {'TrinketType': 1},
            },
            {
                'id': '700', 'category': 'quiver',
                'presentation': {'name': {'locales': {'en': 'Test Quiver'}}},
                'item_types': {'QuiverType': 1},
            },
            {
                'id': '900', 'category': 'resource',
                'presentation': {'name': {'locales': {'en': 'Test Planks'}}},
            },
        ]
        calculations = {'weapons': [
            {'item_id': '100', 'levels': []},
            {'item_id': '101', 'levels': []},
        ]}
        modifiers = {'runes': [{
            'id': '300', 'utility': False,
            'compatible_weapon_classes': [5],
            'gameplay': {'Actions': [{'Id': {'Value': 55}}]},
            'presentation': {
                'name': {'locales': {'en': 'Test Rune'}},
                'description': {'locales': {'en': 'A useful rune effect.'}},
            },
        }]}
        world = {'boons': [{
            'id': '800',
            'presentation': {
                'name': {'locales': {'en': 'Test Echo'}},
                'description': {'locales': {'en': 'Gain <b>power</b>.'}},
            },
            'gameplay': {'Rarity': 2},
        }]}
        systems = {'character_stats': {
            'HeroStats': [{'ReleaseLevelCap': 30, 'AttributesPerLevel': 3}],
            'ExpectedStats': {
                'ExpectedHeroHealth': {'Keys': {'keyframes': [
                    {'time': {'decimal': 1}, 'value': {'decimal': 100}},
                    {'time': {'decimal': 30}, 'value': {'decimal': 300}},
                ]}},
                'ExpectedHeroDamage': {'Keys': {'keyframes': [
                    {'time': {'decimal': 1}, 'value': {'decimal': 14}},
                    {'time': {'decimal': 30}, 'value': {'decimal': 250}},
                ]}},
            },
            'Hunger': {
                'BaseHungerCapacity': {'decimal': 5},
                'MaxUnlockedHungerCapacity': {'decimal': 10},
            },
        }}

        def dataset(name):
            return {
                'nrftw_calculations': calculations,
                'nrftw_modifiers': modifiers,
                'nrftw_media': {'media': [
                    {'item_id': item_id}
                    for item_id in ('100', '200', '300', '500', '600', '700', '900')
                ]},
                'nrftw_world': world,
                'nrftw_systems': systems,
            }.get(name, {})

        with patch(
            'app.no_rest_for_the_wicked.views.release_summary',
            return_value={
                'release_id': 'snapshot-1',
                'steam_build_id': '22928553',
                'release_label': 'Early Access snapshot',
                'release_channel': 'early_access',
            },
        ), patch(
            'app.no_rest_for_the_wicked.views._catalog_items', return_value=items,
        ), patch(
            'app.no_rest_for_the_wicked.views.load_dataset', side_effect=dataset,
        ), patch(
            'app.no_rest_for_the_wicked.views._media_revision', return_value='revision',
        ):
            response = api_nrftw_builder_catalog(
                self.factory.get('/api/soulslike/nrftw/builder/catalog/')
            )

        payload = json.loads(response.content)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(payload['snapshot']['release_channel'], 'early_access')
        self.assertEqual(payload['weapons'][0]['name'], 'Test Sword')
        self.assertEqual(payload['weapons'][0]['crafting']['stations'], ['anvil'])
        self.assertEqual(
            payload['weapons'][0]['crafting']['ingredients'][0]['name'],
            'Test Planks',
        )
        self.assertEqual(payload['weapons'][0]['default_runes'][0]['name'], 'Test Rune')
        self.assertEqual(
            next(row for row in payload['weapons'] if row['id'] == '101')['image_url'],
            '',
        )
        self.assertEqual(payload['shields'][0]['name'], 'Test Shield')
        self.assertEqual(payload['shields'][0]['shield_class'], 'Small Shield')
        self.assertIn('crafting', payload['shields'][0])
        self.assertIn('requirements', payload['shields'][0])
        self.assertEqual(payload['armor'][0]['slot'], 'helm')
        self.assertEqual(payload['armor'][0]['weight_class'], 'Leather')
        self.assertEqual(payload['armor'][0]['drop_level'], 11)
        self.assertTrue(payload['armor'][0]['crafting']['craftable'])
        self.assertEqual(
            payload['armor'][0]['crafting']['ingredients'][0]['quantity'], 3,
        )
        self.assertEqual(payload['rings'][0]['name'], 'Test Ring')
        self.assertFalse(payload['rings'][0]['crafting']['craftable'])
        self.assertEqual(payload['quivers'][0]['name'], 'Test Quiver')
        self.assertEqual(payload['runes'][0]['compatible_weapon_classes'], [5])
        self.assertEqual(payload['runes'][0]['description'], 'A useful rune effect.')
        self.assertEqual(payload['echoes'][0]['name'], 'Test Echo')
        self.assertEqual(payload['echoes'][0]['description'], 'Gain power.')
        self.assertEqual(
            payload['runes'][0]['compatible_weapon_class_names'],
            ['Straight Sword'],
        )
        self.assertEqual(payload['weapons'][0]['weapon_class_id'], 5)
        self.assertEqual(payload['character']['release_level_cap'], 30)
        self.assertEqual(payload['character']['expected_health'][-1]['value'], 300)
        self.assertIn('/nrftw-media/revision/items/300.png', payload['runes'][0]['image_url'])
        self.assertEqual(payload['limitations'], [
            'Character-scaled weapon damage awaits a verified requirement and scaling fixture.',
            'Unconditional gem stat modifiers are applied; conditional effects and rolled enchantments are shown separately.',
        ])

    def test_confirmed_mayhem_builtin_rune_is_pinned_to_its_game_build(self):
        item = {
            'id': '1803458902118588703',
            'category': 'weapon',
            'gameplay': {'BakedCompatibleActions': {}},
        }
        runes = [{
            'id': '704992378633742206',
            'gameplay': {'Actions': [{'Id': {'Value': 3642079973084434}}]},
            'presentation': {
                'name': {'locales': {'en': 'Tremor Slam'}},
            },
        }]

        current = _default_runes_for_item(
            item, runes, 'revision', set(), '22928553',
        )
        future = _default_runes_for_item(
            item, runes, 'revision', set(), 'future-build',
        )

        self.assertEqual([row['name'] for row in current], ['Tremor Slam'])
        self.assertEqual(future, [])

    def test_item_facts_hide_internal_inventory_policy_flags(self):
        weapon = {
            'category': 'weapon',
            'gameplay': {
                'DropLevel': 21,
                'BaseItemValue': 95,
                'MaxItemsInStack': 1,
                'CanBeSold': True,
                'CanBeDropped': True,
                'CanBeDroppedOnDeath': True,
                'UniqueItemConfig': {'IsUnique': False},
            },
        }
        material = {
            'category': 'refined_resource',
            'gameplay': {
                'BaseItemValue': 32,
                'MaxItemsInStack': 99,
                'CanBeDroppedOnDeath': True,
            },
        }

        self.assertEqual(_gameplay_facts(weapon), [])
        self.assertEqual(_gameplay_facts(material), [
            {'label': 'Item value', 'value': 32},
            {'label': 'Stack size', 'value': 99},
        ])

    def test_item_back_links_follow_the_item_catalogue(self):
        self.assertEqual(
            _item_back_link({'category': 'weapon'})['label'], 'All Weapons',
        )
        self.assertEqual(
            _item_back_link({'category': 'armor'})['label'], 'All Armor',
        )
        self.assertEqual(
            _item_back_link({'category': 'trinket'})['label'], 'All Rings',
        )
        self.assertEqual(
            _item_back_link({'category': 'quiver'})['label'], 'All Quivers',
        )
        shield = _item_back_link({'category': 'shield'})
        self.assertEqual(shield['label'], 'All Shields')
        self.assertIn('category=items', shield['url'])
        self.assertIn('item_type=shield', shield['url'])
        self.assertEqual(
            _item_back_link({'category': 'custom'}, is_rune=True)['label'],
            'All Runes',
        )

    def test_recipe_outputs_join_unlock_to_crafting_requirements(self):
        recipe = {'id': '100', 'category': 'recipe'}
        material = {
            'id': '300', 'category': 'resource',
            'presentation': {'name': {'locales': {'en': 'Spruce Planks'}}},
        }
        output = {
            'id': '200', 'category': 'housing',
            'presentation': {'name': {'locales': {'en': 'Carved Pedestal'}}},
            'crafting_stations': ['workbench'],
            'gameplay': {
                'RequiredLearnedRecipe': {'Id': {'Value': 100}},
                'CraftingIngredients': [{
                    'RequiredItem': {'Id': {'Value': 300}},
                    'RequiredItemCount': 5,
                }],
            },
        }
        items = [recipe, material, output]

        rows = _recipe_outputs(
            recipe, items, {row['id']: row for row in items}, 'revision', set(),
        )

        self.assertEqual([row['name'] for row in rows], ['Carved Pedestal'])
        self.assertEqual(rows[0]['crafting']['stations'], ['workbench'])
        self.assertEqual(rows[0]['crafting']['ingredients'][0], {
            'id': '300',
            'name': 'Spruce Planks',
            'quantity': 5,
            'url': '/soulslike/database/no-rest-for-the-wicked/items/spruce-planks-300/',
            'image_url': '',
        })

    def test_exact_localized_rune_aliases_are_collapsed(self):
        presentation = {
            'name': {
                'key': 'items.runes.skyfallShot.Name',
                'locales': {'en': 'Skyfall Shot'},
            },
            'description': {
                'key': 'items.runes.skyfallShot.Description',
                'locales': {'en': 'Rune description'},
            },
        }
        runes = [
            {
                'id': '100', 'utility': False,
                'compatible_weapon_classes': [21],
                'presentation': {**presentation, 'internal_name': 'charge'},
            },
            {
                'id': '200', 'utility': False,
                'compatible_weapon_classes': [21],
                'presentation': {**presentation, 'internal_name': 'skyfallShot'},
            },
        ]

        canonical = _canonical_runes(runes)

        self.assertEqual(len(canonical), 1)
        self.assertEqual(canonical[0]['id'], '200')
        self.assertEqual(canonical[0]['_alias_ids'], ['100', '200'])

    def test_rune_alias_without_name_uses_description_identity(self):
        description = {
            'key': 'items.runes.kickSlash.Description',
            'locales': {'en': 'Slot this rune to gain Kick Slash.'},
        }
        runes = [{
            'id': '100', 'utility': False,
            'presentation': {
                'internal_name': 'critBackstab',
                'description': description,
            },
        }, {
            'id': '200', 'utility': False,
            'presentation': {
                'internal_name': 'kickSlash',
                'name': {
                    'key': 'items.runes.kickSlash.Name',
                    'locales': {'en': 'Kick Slash'},
                },
                'description': description,
            },
        }]

        canonical = _canonical_runes(runes)

        self.assertEqual(len(canonical), 1)
        self.assertEqual(canonical[0]['id'], '200')
        self.assertEqual(canonical[0]['_alias_ids'], ['100', '200'])

    def test_internal_only_rune_is_not_shown_to_players(self):
        canonical = _canonical_runes([{
            'id': '100', 'utility': False,
            'presentation': {'internal_name': 'raiseMinion'},
        }])

        self.assertEqual(canonical, [])

    def test_boss_presentation_preserves_exported_loot_table_ids(self):
        boss = _present_entity({
            'id': '100', 'kind': 'boss',
            'presentation': {'internal_name': 'testBoss'},
            'gameplay': {
                'LootCollection': {'Sources': [
                    {'Id': {'Value': 1470866832674655769}},
                ]},
                'LootCollectionTwoPlayer': {'Sources': [
                    {'Id': {'Value': 1814539077664015731}},
                ]},
            },
        })

        self.assertEqual(boss['loot_reference_count'], 2)
        self.assertEqual(boss['loot_tables'][0], {
            'label': 'Solo', 'ids': ['1470866832674655769'],
        })
        self.assertEqual(boss['loot_tables'][1]['label'], '2 Players')

    def test_boss_presentation_supports_entity_v2_loot_routes(self):
        boss = _present_entity({
            'id': '100', 'kind': 'boss',
            'presentation': {'internal_name': 'testBoss'},
            'gameplay': {},
            'combat_profile': {
                'danger_level_range': {'X': 1, 'Y': 100},
                'affixes': [{'id': '300'}],
            },
            'loot_tables': [
                {'loot_table_id': '1470866832674655769', 'player_count': 1},
                {'loot_table_id': '1814539077664015731', 'player_count': 2},
            ],
        })

        self.assertEqual(boss['danger_min'], 1)
        self.assertEqual(boss['affix_count'], 1)
        self.assertEqual(boss['loot_reference_count'], 2)
        self.assertEqual(boss['loot_tables'][0], {
            'label': 'Solo', 'ids': ['1470866832674655769'],
        })
        self.assertEqual(boss['loot_tables'][1]['label'], '2 Players')

    def test_entity_v2_combat_and_resolved_loot_are_presented(self):
        entity = {
            'id': '1224234026857907349',
            'loot_tables': [{
                'loot_table_id': '1671226740967705319',
                'player_count': 1,
            }],
            'combat_profile': {
                'affixes': [{
                    'id': '168734273466084700',
                    'combat_modifiers': {
                        'resolved': True,
                        'modifiers': [{
                            'stat': 'max_health',
                            'modification_type': 'percentage',
                            'curve': {'samples': [
                                {'level': 15, 'decimal': 1},
                            ]},
                        }],
                    },
                }],
                'evaluated': {
                    'stats': [{
                        'stat': 'max_health',
                        'samples': [{
                            'level': 15, 'value': {'decimal': 420},
                        }],
                    }, {
                        'stat': 'damage',
                        'samples': [{
                            'level': 15, 'value': {'decimal': 35.7999267578125},
                        }],
                    }],
                    'weaknesses': [{
                        'stat': 'fire_armor', 'modifier': -0.25,
                    }],
                    'resistances': [{
                        'stat': 'physical_armor', 'modifier': 0.33,
                    }],
                },
            },
        }
        items = [{
            'id': '1978135680961855810',
            'presentation': {'name': {'locales': {'en': 'Human Bone'}}},
        }]
        loot_tables = {'1671226740967705319': {
            'id': '1671226740967705319',
            'resolved': True,
            'groups': [{
                'index': 0,
                'roll_counts': [{
                    'count': 1, 'frequency': {'decimal': 50},
                }],
                'loots': [{
                    'specific_item_id': '1978135680961855810',
                    'specific_item_name': 'Human Bone',
                    'amount_min': 1, 'amount_max': 1,
                    'frequency': {'decimal': 3},
                    'rarity_mask': 15, 'filter': None,
                }],
            }],
        }}

        combat = _present_combat_profile(entity, 15)
        with patch(
            'app.no_rest_for_the_wicked.views.load_dataset',
            return_value={'media': [{'item_id': items[0]['id']}]},
        ):
            routes = _present_resolved_loot(
                entity, loot_tables, {items[0]['id']: items[0]}, 'revision',
            )

        self.assertEqual(combat['selected_level'], 15)
        self.assertEqual(combat['health'], '420')
        self.assertEqual(combat['base_damage'], '35.8')
        self.assertEqual(combat['affixes'][0]['effects'][0]['effect'], '+100%')
        self.assertEqual(combat['weaknesses'][0], {
            'stat': 'Fire Damage', 'effect': '25% vulnerability',
        })
        self.assertEqual(combat['resistances'][0], {
            'stat': 'Physical Damage', 'effect': '33% resistance',
        })
        self.assertEqual(routes[0]['label'], 'Solo')
        self.assertEqual(routes[0]['display_label'], 'Drops')
        self.assertEqual(routes[0]['row_count'], 1)
        self.assertEqual(routes[0]['groups'][0]['rows'][0]['name'], 'Human Bone')
        self.assertEqual(routes[0]['groups'][0]['rows'][0]['selection_chance'], '100.0%')
        self.assertEqual(routes[0]['groups'][0]['roll_counts'][0]['chance'], '100.0%')
        self.assertIn(
            '/nrftw-media/revision/items/1978135680961855810.png',
            routes[0]['groups'][0]['rows'][0]['image_url'],
        )

    def test_gathering_nodes_are_grouped_into_player_facing_materials(self):
        item = {
            'id': '1978135680961855810',
            'presentation': {'name': {'locales': {'en': 'Human Bone'}}},
        }
        nodes = [{
            'id': 'scene:1',
            'node_kind': 'digging',
            'region': {'canonical_region': {
                'id': '100', 'internal_name': 'coastARPGRegion',
            }},
            'loot': [{'items': [{
                'item_id': item['id'], 'item_name': 'Human Bone',
            }]}],
        }, {
            'id': 'scene:2',
            'node_kind': 'digging',
            'region': {'canonical_region': {
                'id': '100', 'internal_name': 'coastARPGRegion',
            }},
            'loot': [{'items': [{
                'item_id': item['id'], 'item_name': 'Human Bone',
            }]}],
        }]

        rows = _gathering_material_rows(
            nodes, {item['id']: item}, 'revision',
        )

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['name'], 'Human Bone')
        self.assertEqual(rows[0]['node_count'], 2)
        self.assertEqual(rows[0]['methods'], ['Digging'])
        self.assertEqual(rows[0]['regions'], ['Coast'])

    def test_challenge_copy_is_split_into_player_facing_objective(self):
        introduction, objective = _clean_objective_text({
            'locales': {'en': (
                'Help Sacrament.\n\n<color=#89888b>OBJECTIVE:</color>\n'
                '<color=#f2e6bd>Unearth Digging Spots</color>'
            )},
        })

        self.assertEqual(introduction, 'Help Sacrament.')
        self.assertEqual(objective, 'Unearth Digging Spots')

    def test_challenge_tiers_collapse_without_losing_distinct_objectives(self):
        rows = _collapse_player_variants([{
            'name': 'Brought to Heel', 'objectives': ['Chop Down Trees'],
            'meta': [], 'search_text': 'trees',
        }, {
            'name': 'Brought to Heel', 'objectives': ['Mine Copper Ore Veins'],
            'meta': [], 'search_text': 'ore',
        }], 'objective variants')

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['objectives'], [
            'Chop Down Trees', 'Mine Copper Ore Veins',
        ])
        self.assertIn('2 objective variants', rows[0]['meta'])

    def test_upgrade_presentation_preserves_each_levels_costs(self):
        item = {
            'id': '100',
            'presentation': {'name': {'locales': {'en': 'Copper Ore'}}},
        }
        record = {
            'id': '200',
            'presentation': {'internal_name': 'greatSwordUpgradeTemplate'},
            'gameplay': {'UpgradeLevels': [{
                'GoldCost': 75,
                'MinutesToComplete': {'RawValue': 0},
                'RequiredItems': [{
                    'RequiredItem': {'Id': {'Value': 100}},
                    'RequiredItemCount': 3,
                }],
            }]},
        }

        row = _present_system_record(
            'upgrades', record, {'100': item}, 'revision',
        )

        self.assertEqual(row['upgrade_levels'][0]['gold'], 75)
        self.assertEqual(row['upgrade_levels'][0]['timer_label'], 'Instant')
        self.assertEqual(
            row['upgrade_levels'][0]['required_items'][0]['count'], 3,
        )

    def test_boss_variants_are_grouped_as_one_encounter(self):
        groups = _boss_groups([{
            'id': '100', 'kind': 'boss',
            'presentation': {
                'internal_name': 'npcExampleBoss',
                'name': {'locales': {'en': 'Example Boss'}},
            },
            'gameplay': {},
        }, {
            'id': '200', 'kind': 'boss',
            'presentation': {
                'internal_name': 'npcExampleBossBounty',
                'name': {'locales': {'en': 'Example Boss'}},
            },
            'gameplay': {},
        }])

        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]['variant_count'], 2)
        self.assertEqual(
            [row['variant_label'] for row in groups[0]['variants']],
            ['Standard', 'Bounty'],
        )

    def test_equipment_catalog_routes_are_stable(self):
        self.assertEqual(reverse('questlog_web_nrftw_armor'), '/soulslike/nrftw/armor/')
        self.assertEqual(reverse('questlog_web_nrftw_rings'), '/soulslike/nrftw/rings/')
        self.assertEqual(reverse('questlog_web_nrftw_quivers'), '/soulslike/nrftw/quivers/')
        self.assertEqual(reverse('questlog_web_nrftw_runes'), '/soulslike/nrftw/runes/')
        self.assertEqual(reverse('questlog_web_nrftw_gems'), '/soulslike/nrftw/gems/')
        self.assertEqual(reverse('questlog_web_nrftw_world'), '/soulslike/nrftw/world/')
        self.assertEqual(
            reverse('questlog_web_nrftw_world_domain', args=['boons']),
            '/soulslike/nrftw/world/boons/',
        )

    def test_gem_presentation_uses_family_and_catalog_item(self):
        item = {
            'id': '61995666478825046',
            'category': 'custom',
            'presentation': {'name': {'locales': {'en': 'Tiny Fang'}}},
            'item_types': {'CustomItemType': 7},
        }
        gem = {
            'id': item['id'],
            'families': ['fang'],
            'presentation': {
                'description': {'locales': {'en': 'Infuses weapons and armor.'}},
            },
        }

        presented = _present_gem(
            gem, {item['id']: item}, revision='revision', media_ids=set(),
        )

        self.assertEqual(presented['name'], 'Tiny Fang')
        self.assertEqual(presented['family_label'], 'Fang')
        self.assertEqual(presented['filter_types'], ['fang'])
        self.assertEqual(
            presented['url'],
            '/soulslike/database/no-rest-for-the-wicked/items/tiny-fang-61995666478825046/',
        )

    def test_gem_effects_are_joined_to_player_facing_equipment_slots(self):
        item = {
            'gameplay': {'Enchants': [
                [0, 4],
                [
                    {'Id': {'Value': 111}},
                    {'Id': {'Value': 222}},
                ],
            ]},
        }
        sources = {
            'enchantments': {
                '111': {'modifier_id': '333', 'presentation': {}},
                '222': {'modifier_id': '444', 'presentation': {}},
            },
            'effects': {
                '333': {
                    'presentation': {'description': {'locales': {
                        'en': 'Damage increased by {0}',
                    }}},
                    'gameplay': {'Scaling': {
                        'BaseValue': {'RawValue': 9830},
                    }},
                },
                '444': {
                    'presentation': {'description': {'locales': {
                        'en': '[StatFocus] Focus increased by {0}',
                    }}},
                    'gameplay': {'Scaling': {
                        'BaseValue': {'RawValue': 655360},
                    }},
                },
            },
        }

        effects = _gem_effects(item, sources)

        self.assertEqual(effects[0]['slot'], 'Weapon')
        self.assertEqual(effects[0]['description'], 'Damage increased by 15%')
        self.assertEqual(effects[1]['slot'], 'Helmet')
        self.assertEqual(effects[1]['description'], 'Focus increased by 10')

    def test_gem_effect_calculation_separates_static_and_conditional_stats(self):
        static = _gem_effect_calculation({
            'presentation': {'internal_name': 'maxStaminaIncreased.majorModifierA'},
            'gameplay': {'EntityCondition': None, 'Modifiers': [[
                1257516216,
                {
                    'ModificationType': 1,
                    'StatType': 1,
                    'ScalingData': {'CurveLogic': [0, {
                        'BaseValue': {'RawValue': 9830},
                    }]},
                },
            ]]},
        })
        conditional = _gem_effect_calculation({
            'presentation': {'internal_name': 'atFullFocus'},
            'gameplay': {
                'EntityCondition': [1, {'Threshold': {'RawValue': 65536}}],
                'Modifiers': [[1379808756, {
                    'GroupProxyFlags': 2080,
                    'ScalingData': {'CurveLogic': [0, {
                        'BaseValue': {'RawValue': 19661},
                    }]},
                }]],
            },
        })

        self.assertEqual(static['classification'], 'deterministic')
        self.assertEqual(static['application'], 'character')
        self.assertEqual(static['stat'], 'stamina')
        self.assertAlmostEqual(static['value'], 9830 / 65536)
        self.assertEqual(conditional['classification'], 'conditional')
        self.assertTrue(conditional['conditional'])

    def test_release_validation_rejects_unresolved_gem_effects(self):
        payloads = {
            'nrftw_items': {'items': [{
                'id': '100',
                'item_types': {'CustomItemType': 7},
                'gameplay': {'Enchants': [
                    [3], [{'Id': {'Value': 200}}],
                ]},
            }]},
            'nrftw_modifiers': {'enchantments': [{
                'id': '200', 'modifier_id': '300',
            }]},
            'nrftw_systems': {'status_modifiers': []},
        }

        with self.assertRaisesRegex(CommandError, 'unresolved infusion effect'):
            _validate_gem_effect_joins(payloads)

        payloads['nrftw_systems']['status_modifiers'] = [{
            'id': '300',
            'presentation': {'description': {'locales': {
                'en': 'Focus Cost reduced by {0}',
            }}},
        }]
        _validate_gem_effect_joins(payloads)

    def test_boss_registry_uses_stable_entity_ids(self):
        entities = {'entities': [{
            'id': '28886172581790096',
            'kind': 'boss',
            'presentation': {
                'name': {'locales': {'en': 'The Riven Twins'}},
                'internal_name': 'npcRivenTwinsBoss',
            },
            'gameplay': {'NativeRegions': [33]},
        }, {
            'id': '300',
            'kind': 'boss',
            'presentation': {
                'name': {'locales': {'en': 'The Riven Twins'}},
                'internal_name': 'npcRivenTwinsBounty',
            },
            'gameplay': {'NativeRegions': [33]},
        }, {
            'id': '100', 'kind': 'normal',
            'presentation': {'internal_name': 'notABoss'},
        }]}
        with patch(
            'app.no_rest_for_the_wicked.releases.load_dataset',
            return_value=entities,
        ):
            bosses = nrftw_boss_registry()

        self.assertEqual(len(bosses), 1)
        self.assertEqual(bosses[0]['key'], '28886172581790096')
        self.assertEqual(bosses[0]['name'], 'The Riven Twins')
        self.assertEqual(bosses[0]['region'], 'Region 33')
        self.assertEqual(bosses[0]['variant_count'], 2)

    def test_shared_boss_api_and_run_seed_use_nrftw_registry(self):
        registry = [{
            'key': '28886172581790096', 'name': 'The Riven Twins',
            'location': 'Region 33', 'region': 'Region 33',
            'tier': 'great_enemy',
        }]
        with patch(
            'app.no_rest_for_the_wicked.releases.nrftw_boss_registry',
            return_value=registry,
        ):
            response = api_sl_boss_registry(
                self.factory.get('/api/soulslike/bosses/?game=nrftw')
            )
            rows = _session_boss_rows(None, 'nrftw', 'early_access')

        payload = json.loads(response.content)
        self.assertEqual(payload['mode'], 'early_access')
        self.assertEqual(payload['bosses'], registry)
        self.assertEqual(rows[0][0], '28886172581790096')

    def test_weapon_progression_uses_stable_string_id(self):
        items = [{
            'id': '100', 'category': 'weapon',
            'presentation': {'name': {'locales': {'en': 'Test Sword'}}},
        }]
        calculations = {'weapons': [{
            'item_id': '100',
            'levels': [{
                'upgrade_level': 1,
                'stats': [{'stat_type': 0, 'value': {'decimal': 16}}],
            }],
        }]}
        with patch(
            'app.no_rest_for_the_wicked.views._catalog_items', return_value=items,
        ), patch(
            'app.no_rest_for_the_wicked.views.load_dataset',
            return_value=calculations,
        ):
            response = api_nrftw_weapon_progression(
                self.factory.get('/api/soulslike/nrftw/builder/weapons/100/'),
                '100',
            )

        payload = json.loads(response.content)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(payload['item_id'], '100')
        self.assertEqual(payload['levels'][0]['stats']['0'], 16)
        self.assertEqual(len(payload['levels']), 30)

    def test_saved_build_payload_rejects_unknown_and_wrong_slot_ids(self):
        items = [
            {'id': '100', 'category': 'weapon'},
            {'id': '200', 'category': 'shield'},
            {'id': '500', 'category': 'armor', 'item_types': {'ArmourType': 1}},
            {'id': '600', 'category': 'trinket'},
            {'id': '700', 'category': 'quiver'},
            {
                'id': '900', 'category': 'custom',
                'item_types': {'CustomItemType': 7},
                'gameplay': {'Enchants': [
                    [0], [{'Id': {'Value': 901}}],
                ]},
            },
        ]
        modifiers = {'runes': [
            {'id': '300', 'utility': False},
            {'id': '400', 'utility': True},
        ], 'enchantments': [
            {'id': '901', 'modifier_id': '902'},
        ]}
        systems = {'status_modifiers': [{
            'id': '902',
            'presentation': {'description': {'locales': {
                'en': 'Damage increased by {0}',
            }}},
            'gameplay': {'Scaling': {'BaseValue': {'RawValue': 6554}}},
        }]}
        world = {'boons': [{'id': '800'}]}

        def dataset(name):
            if name == 'nrftw_world':
                return world
            if name == 'nrftw_systems':
                return systems
            return modifiers

        with patch(
            'app.no_rest_for_the_wicked.views.release_summary',
            return_value={'release_id': 'snapshot-1'},
        ), patch(
            'app.no_rest_for_the_wicked.views._catalog_items', return_value=items,
        ), patch(
            'app.no_rest_for_the_wicked.views.load_dataset', side_effect=dataset,
        ):
            payload = _nrftw_build_payload({
                'sets': [{
                    'weapon': '100', 'level': 99, 'offhand': '700',
                    'runes': ['300', '400', '999', ''],
                }],
                'utility': ['400', '300', '999', ''],
                'armor': {'helm': '500', 'body': '500'},
                'armor_levels': {'helm': 99, 'body': 12},
                'rings': ['600', '999', ''],
                'ring_rolls': [[
                    {'stat': 'fire_damage_taken', 'interval': 2},
                    {'stat': 'fire_damage_taken', 'interval': 0.2},
                    {'stat': 'durability', 'interval': -1},
                    {'stat': 'internal_stat', 'interval': 0.5},
                ], [{'stat': 'durability', 'interval': 0.5}], []],
                'rarities': {'weapon_0': 'rare'},
                'gems': {'weapon_0': ['900', '900', '900', '900']},
                'character': {
                    'level': 30,
                    'attributes': {'health': 20, 'strength': 30},
                },
                'run_mode': 'crucible',
                'echoes': ['800', '999', '800'],
            })

        self.assertEqual(payload['snapshot'], 'snapshot-1')
        self.assertEqual(payload['sets'][0]['weapon'], '100')
        self.assertEqual(payload['sets'][0]['offhand'], '700')
        self.assertEqual(payload['sets'][0]['level'], 30)
        self.assertEqual(payload['sets'][0]['runes'], ['300', '', '', ''])
        self.assertEqual(payload['armor'], {
            'helm': '500', 'body': '', 'gloves': '', 'legs': '',
        })
        self.assertEqual(payload['armor_levels'], {
            'helm': 30, 'body': 12, 'gloves': 1, 'legs': 1,
        })
        self.assertEqual(payload['rings'], ['600', '', ''])
        self.assertEqual(payload['ring_rolls'], [[
            {'stat': 'fire_damage_taken', 'interval': 1.0},
            {'stat': 'durability', 'interval': 0.0},
        ], [], []])
        self.assertEqual(payload['schema'], 8)
        self.assertEqual(payload['rarities']['weapon_0'], 'rare')
        self.assertEqual(payload['gems']['weapon_0'], ['900', '', '', ''])
        self.assertIn('calculation_profile', payload)
        self.assertEqual(payload['character']['level'], 30)
        self.assertEqual(payload['character']['attributes']['health'], 20)
        self.assertEqual(payload['character']['attributes']['strength'], 30)
        self.assertEqual(payload['character']['attributes']['faith'], 10)
        self.assertEqual(payload['utility'], ['400', '', '', ''])
        self.assertEqual(payload['run_mode'], 'crucible')
        self.assertEqual(payload['echoes'], ['800'])

    def test_equipment_rarity_controls_gem_socket_capacity(self):
        standard = {'gameplay': {'UniqueItemConfig': {'IsUnique': False}}}
        unique = {'gameplay': {
            'UniqueItemConfig': {'IsUnique': True, 'UniqueRarity': 3},
        }}

        self.assertEqual(_equipment_rarity(standard, 'rare'), 'rare')
        self.assertEqual(_equipment_rarity(standard, 'unique'), 'common')
        self.assertEqual(_equipment_rarity(unique, 'common'), 'unique')
        self.assertEqual(_gem_socket_capacity('common'), 4)
        self.assertEqual(_gem_socket_capacity('rare'), 1)
        self.assertEqual(_gem_socket_capacity('plagued'), 1)
        self.assertEqual(_gem_socket_capacity('unique'), 1)

    def test_equipment_rarity_rules_are_decoded_from_balance_export(self):
        balance = {'sections': {'Rarities': {'Definitions': {'entries': [
            {'key': 0, 'value': {
                'UnlockedGemSlots': 4, 'UnlockedRuneSlots': 4,
                'EnchantmentGroups': {},
            }},
            {'key': 1, 'value': {
                'UnlockedGemSlots': 1, 'UnlockedRuneSlots': 4,
                'EnchantmentGroups': [{
                    'rarityType': 0,
                    'EnchantmentCountMin': 1,
                    'EnchantmentCountMax': 3,
                }],
            }},
            {'key': 2, 'value': {
                'UnlockedGemSlots': 1, 'UnlockedRuneSlots': 4,
                'EnchantmentGroups': [
                    {'rarityType': 1, 'EnchantmentCountMin': 2,
                     'EnchantmentCountMax': 4},
                    {'rarityType': 2, 'EnchantmentCountMin': 1,
                     'EnchantmentCountMax': 1},
                ],
            }},
            {'key': 3, 'value': {
                'UnlockedGemSlots': 1, 'UnlockedRuneSlots': 4,
                'EnchantmentGroups': [{
                    'rarityType': 3,
                    'EnchantmentCountMin': 1,
                    'EnchantmentCountMax': 4,
                }],
            }},
        ]}}}}

        rules = _equipment_rarity_rules(balance)

        self.assertEqual(
            [(row['key'], row['gem_slots']) for row in rules],
            [('common', 4), ('rare', 1), ('plagued', 1), ('unique', 1)],
        )
        self.assertEqual(rules[1]['enchantment_max'], 3)
        self.assertEqual(rules[2]['enchantment_min'], 2)
        self.assertEqual(rules[2]['tradeoff_min'], 1)
        self.assertEqual(rules[3]['enchantment_max'], 4)
        self.assertTrue(rules[3]['fixed_enchantments'])

    def test_build_revision_comparison_uses_player_names_not_internal_ids(self):
        releases = {
            ('old', 'nrftw_items'): {'items': [{
                'id': '100',
                'presentation': {'name': {'locales': {'en': 'Old Sword'}}},
            }]},
            ('new', 'nrftw_items'): {'items': [{
                'id': '200',
                'presentation': {'name': {'locales': {'en': 'New Sword'}}},
            }]},
        }
        with patch(
            'app.no_rest_for_the_wicked.views.load_release_dataset',
            side_effect=lambda release, dataset: releases.get((release, dataset), {}),
        ):
            changes = _compare_build_payloads(
                {'sets': [{'weapon': '100', 'level': 1}]}, 'old',
                {'sets': [{'weapon': '200', 'level': 2}]}, 'new',
            )

        self.assertIn({
            'section': 'Set 1', 'label': 'Weapon',
            'before': 'Old Sword', 'after': 'New Sword',
        }, changes)
        self.assertNotIn('100', json.dumps(changes))
        self.assertNotIn('200', json.dumps(changes))

    def test_regions_join_exported_enemies_and_bosses(self):
        regions = [{
            'id': '1',
            'presentation': {'internal_name': 'namelessPassRPGRegion'},
            'gameplay': {'GameplayBalanceRegion': 12},
        }]
        entities = [
            {
                'id': '100', 'kind': 'boss',
                'presentation': {'internal_name': 'testBoss'},
                'gameplay': {'NativeRegions': [12]},
            },
            {
                'id': '200', 'kind': 'normal',
                'presentation': {'internal_name': 'testEnemy'},
                'gameplay': {'NativeRegions': [12]},
            },
        ]
        with patch(
            'app.no_rest_for_the_wicked.views._entity_media_url', return_value='',
        ):
            rows = _region_rows(regions, entities)
        self.assertEqual(rows[0]['bosses'][0]['name'], 'Test')
        self.assertEqual(rows[0]['enemies'][0]['name'], 'Test Enemy')
