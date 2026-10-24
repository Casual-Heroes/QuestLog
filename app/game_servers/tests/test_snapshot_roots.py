import os
import tempfile

from django.test import SimpleTestCase

from app.game_servers.management.commands.snapshot_palworld_stats import (
    _find_palworld_save_dir,
    _instance_roots,
)


class PalworldSnapshotRootTests(SimpleTestCase):
    def test_server_b_default_datastore_is_a_fallback(self):
        roots = _instance_roots(
            'CH-HeroesofPalpagos02',
            '/mnt/remote/serverc/gamestorage2/CH-HeroesofPalpagos02',
        )

        self.assertEqual(
            roots[0],
            '/mnt/remote/serverc/gamestorage2/CH-HeroesofPalpagos02',
        )
        self.assertIn(
            '/home/amp/.ampdata/instances/CH-HeroesofPalpagos02',
            roots,
        )
        self.assertIn(
            '/mnt/remote/serverb/ampdata/instances/CH-HeroesofPalpagos02',
            roots,
        )

    def test_save_discovery_accepts_amp_default_instance_layout(self):
        with tempfile.TemporaryDirectory() as root:
            world = os.path.join(
                root,
                'palworld',
                '2394010',
                'Pal',
                'Saved',
                'SaveGames',
                '0',
                'WORLDID',
            )
            os.makedirs(world)
            level_save = os.path.join(world, 'Level.sav')
            with open(level_save, 'wb') as handle:
                handle.write(b'test')

            self.assertEqual(_find_palworld_save_dir(root), world)
