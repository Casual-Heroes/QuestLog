"""Native file pin integrity, no production data or database access."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from . import research_pins as pins
from .protocol import Denied


class NativeDependencyPinsTests(TestCase):
    def test_replacement_and_in_place_change_invalidate_cached_digest(self):
        with TemporaryDirectory() as directory, patch.object(pins, 'ROOT', Path(directory)):
            path = Path(directory)/'app/fixture.py'
            path.parent.mkdir(); path.write_text('one')
            document = {'schema': pins.SCHEMA, 'game': 'err', 'version': 'fixture',
                'files': [pins.entry('err', 'app/fixture.py')]}
            self.assertTrue(pins.verify(document))
            path.write_text('two')
            with self.assertRaises(Denied):
                pins.verify(document)
            replacement = path.with_suffix('.new'); replacement.write_text('new')
            replacement.replace(path)
            with self.assertRaises(Denied):
                pins.verify(document)

    def test_no_credentials_path_traversal_or_cross_game_data(self):
        for path in ('.env', 'app/../.env', '/etc/passwd',
                     'app/runtime_data/crimson_desert/receipt.json', 'app/fixture.py/../../.env'):
            with self.subTest(path=path), self.assertRaises(Denied):
                pins.checked_path('err', path)

    def test_symlink_dependency_and_duplicate_entries_rejected(self):
        with TemporaryDirectory() as directory, patch.object(pins, 'ROOT', Path(directory)):
            app = Path(directory)/'app'; app.mkdir()
            (app/'a.py').write_text('one'); (app/'b.py').symlink_to(app/'a.py')
            with self.assertRaises(Denied):
                pins.entry('err', 'app/b.py')
            item = pins.entry('err', 'app/a.py')
            with self.assertRaises(Denied):
                pins.verify({'schema': pins.SCHEMA, 'game': 'err', 'version': 'fixture',
                             'files': [item, item]})
