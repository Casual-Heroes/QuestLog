import json
import os
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase
from django.urls import resolve, reverse

from app.questlog_web.enshrouded_realm import (
    kfc_catalog,
    progression_status,
    public_server_config,
    realm_snapshot,
    server_root_candidates,
    world_save_status,
)
from app.questlog_web.views_pages import survival_enshrouded


class EnshroudedRealmReaderTests(SimpleTestCase):
    def test_server_roots_require_explicit_environment_configuration(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(server_root_candidates(), [])
            self.assertFalse(realm_snapshot()['available'])

    def test_server_roots_are_loaded_from_the_environment(self):
        with (
            tempfile.TemporaryDirectory() as first,
            tempfile.TemporaryDirectory() as second,
        ):
            configured = os.pathsep.join([first, second])
            with patch.dict(
                os.environ, {'ENSHROUDED_SERVER_ROOTS': configured}, clear=True,
            ):
                roots = server_root_candidates()

            self.assertEqual(
                roots, [Path(first).resolve(), Path(second).resolve()],
            )

    def test_unreadable_server_root_returns_an_unavailable_snapshot(self):
        with (
            patch.dict(
                os.environ,
                {'ENSHROUDED_SERVER_ROOTS': '/srv/unreadable-enshrouded'},
                clear=True,
            ),
            patch.object(Path, 'is_file', side_effect=PermissionError),
        ):
            snapshot = realm_snapshot()

        self.assertFalse(snapshot['available'])
        self.assertEqual(snapshot['progression']['state'], 'unavailable')

    def make_root(self, parent: str) -> Path:
        root = Path(parent)
        (root / 'savegame').mkdir()
        (root / 'logs').mkdir()
        (root / 'logs' / 'enshrouded_server.log').write_text(
            '[I 00:00:00,474] Game Version (SVN): 1265863\n',
            encoding='utf-8',
        )
        (root / 'enshrouded_server.json').write_text(json.dumps({
            'name': 'ShroudQuest',
            'password': 'never-public',
            'ip': '10.0.0.7',
            'queryPort': 15637,
            'slotCount': 16,
            'gameSettingsPreset': 'Custom',
            'enableTextChat': True,
            'userGroups': [{'name': 'Admin', 'password': 'also-secret'}],
            'gameSettings': {
                'playerHealthFactor': 1,
                'enableDurability': True,
                'fromHungerToStarving': 600_000_000_000,
                'bossDamageFactor': 2,
                'bossHealthFactor': 2.25,
                'experienceCombatFactor': 0.5,
                'dayTimeDuration': 1_800_000_000_000,
                'fishingDifficulty': 'Hard',
                'futureRule': 'NewMode',
                'futureSecretToken': 'do-not-publish',
            },
        }), encoding='utf-8')
        return root

    def test_public_config_is_allowlisted_and_formats_challenge_values(self):
        with tempfile.TemporaryDirectory() as directory:
            config = public_server_config(self.make_root(directory))

        serialized = json.dumps(config)
        self.assertNotIn('never-public', serialized)
        self.assertNotIn('also-secret', serialized)
        self.assertNotIn('10.0.0.7', serialized)
        self.assertEqual(config['name'], 'ShroudQuest')
        self.assertIn(
            {'key': 'bossHealthFactor', 'label': 'Boss health', 'value': '2.25×'},
            config['challenge'],
        )
        self.assertIn(
            {'key': 'fromHungerToStarving', 'label': 'Hunger to starving', 'value': '10 min'},
            config['challenge'],
        )
        self.assertIn(
            {'key': 'dayTimeDuration', 'label': 'Day length', 'value': '30 min'},
            config['challenge'],
        )
        self.assertIn(
            {'key': 'futureRule', 'label': 'Future rule', 'value': 'NewMode'},
            config['challenge'],
        )
        self.assertNotIn('do-not-publish', serialized)
        self.assertEqual(
            [group['title'] for group in config['challenge_groups']],
            [
                'Player survival', 'Enemies and bosses', 'Progression',
                'World and resources', 'Additional server rules',
            ],
        )

    def test_world_status_uses_the_indexed_rolling_save(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self.make_root(directory)
            save_dir = root / 'savegame'
            (save_dir / '3ad85aea-index').write_text(
                json.dumps({'latest': 2, 'time': 1_700_000_000}),
                encoding='utf-8',
            )
            for suffix in ('', '-1', '-2'):
                (save_dir / f'3ad85aea{suffix}').write_bytes(b'world-state')
            os.utime(save_dir / '3ad85aea-2', (1_700_000_100, 1_700_000_100))

            status = world_save_status(root, now=1_700_000_400)

        self.assertEqual(status['saved_at'], 1_700_000_100)
        self.assertEqual(status['state'], 'fresh')
        self.assertEqual(status['rolling_copy_count'], 3)

    def test_snapshot_can_use_a_configured_read_only_root(self):
        with tempfile.TemporaryDirectory() as directory:
            self.make_root(directory)
            with patch.dict(os.environ, {'ENSHROUDED_SERVER_ROOTS': directory}):
                snapshot = realm_snapshot()

        self.assertTrue(snapshot['available'])
        self.assertEqual(snapshot['config']['name'], 'ShroudQuest')
        self.assertTrue(snapshot['kfc']['available'])
        self.assertEqual(snapshot['kfc']['item_records'], 4_207)
        self.assertEqual(snapshot['progression']['state'], 'prepared')
        self.assertEqual(
            [(stage['player_cap'], stage['item_cap']) for stage in snapshot['progression']['schedule']],
            [(28, 30), (39, 40), (50, 55)],
        )

    def test_kfc_catalog_is_hidden_when_the_server_revision_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self.make_root(directory)
            (root / 'logs' / 'enshrouded_server.log').write_text(
                '[I 00:00:00,474] Game Version (SVN): 9999999\n',
                encoding='utf-8',
            )

            catalog = kfc_catalog(root)

        self.assertFalse(catalog['available'])
        self.assertEqual(catalog['revision'], '9999999')
        self.assertIn('fresh KFC export', catalog['reason'])

    def test_progression_is_active_only_when_files_and_startup_log_confirm_it(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self.make_root(directory)
            (root / 'dbghelp.dll').write_bytes(b'loader')
            ember = root / 'mods' / 'Ember'
            (ember / 'src').mkdir(parents=True)
            (ember / 'mod.json').write_text('{}', encoding='utf-8')
            (ember / 'src' / 'User_Config_Overrides.lua').write_text(
                'PlayerLevelCap = 17\nItemLevelCap = 18\nMaxFlameAltars_Cap = 21\n',
                encoding='utf-8',
            )
            (root / 'logs' / '2026-10-15.eml.log').write_text(
                '{"fields":{"message":"Running lua with options: patch"}}\n'
                '{"fields":{"message":"Running mod","mod_id":"EMBER"}}\n'
                '{"fields":{"message":"altarsPerFlameLevel scanned=21 changed=20 skipped=1 failed=0 multiplier=1.3125 cap=21"}}\n'
                '{"fields":{"message":"BalancingTable patchedFields=3 playerLevelMax=100 playerLevelCap=17 itemLevelCap=18"}}\n'
                '{"fields":{"message":"Applied 1 patches"}}\n'
                '{"fields":{"message":"Attaching runtime loader"}}\n',
                encoding='utf-8',
            )

            status = progression_status(root, kfc_catalog(root))

        self.assertEqual(status['state'], 'active')
        self.assertEqual(status['active_caps'], {
            'player_cap': 17, 'item_cap': 18, 'altar_cap': 21,
        })

    def test_progression_rejects_an_old_eml_session_with_different_caps(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self.make_root(directory)
            (root / 'dbghelp.dll').write_bytes(b'loader')
            ember = root / 'mods' / 'Ember'
            (ember / 'src').mkdir(parents=True)
            (ember / 'mod.json').write_text('{}', encoding='utf-8')
            (ember / 'src' / 'User_Config_Overrides.lua').write_text(
                'PlayerLevelCap = 17\nItemLevelCap = 18\nMaxFlameAltars_Cap = 21\n',
                encoding='utf-8',
            )
            (root / 'logs' / '2026-10-15.eml.log').write_text(
                '{"fields":{"message":"Running lua with options: patch"}}\n'
                '{"fields":{"message":"Running mod","mod_id":"EMBER"}}\n'
                '{"fields":{"message":"altarsPerFlameLevel scanned=21 changed=20 skipped=1 failed=0 multiplier=1.0 cap=16"}}\n'
                '{"fields":{"message":"BalancingTable patchedFields=3 playerLevelMax=100 playerLevelCap=28 itemLevelCap=30"}}\n'
                '{"fields":{"message":"Applied 1 patches"}}\n'
                '{"fields":{"message":"Attaching runtime loader"}}\n',
                encoding='utf-8',
            )

            status = progression_status(root, kfc_catalog(root))

        self.assertEqual(status['state'], 'pending')


class EnshroudedHubRouteTests(SimpleTestCase):
    def test_canonical_route_uses_the_enshrouded_hub(self):
        match = resolve('/survival/enshrouded/')

        self.assertIs(match.func, survival_enshrouded)
        self.assertEqual(reverse('survival_enshrouded'), '/survival/enshrouded/')

    def test_common_misspelling_has_a_permanent_redirect_route(self):
        match = resolve('/survival/enshourded/')

        self.assertEqual(match.url_name, 'survival_enshourded_legacy_redirect')

    def test_hub_template_keeps_automatic_and_community_data_distinct(self):
        template = (
            Path(__file__).resolve().parent
            / 'questlog_web/templates/questlog_web/survival_enshrouded.html'
        ).read_text(encoding='utf-8')

        self.assertIn('Verified automatically', template)
        self.assertIn('Community documented', template)
        self.assertIn('Save-reader expansion', template)
        self.assertIn('Dungeons and ruins', template)
        self.assertIn('Community bases', template)
        self.assertIn('Leveling and world progression', template)
        self.assertIn('Weekly level locks', template)
        self.assertIn('Standard game rules', template)
        self.assertNotIn('What the KFC game data can add', template)
        self.assertNotIn('Indexed resources', template)
        self.assertIn('realm.config.challenge_groups', template)
