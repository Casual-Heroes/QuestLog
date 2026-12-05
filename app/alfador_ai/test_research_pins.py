"""Native file pin integrity, no production data or database access."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from . import research_pins as pins
from .protocol import Denied


class NativeDependencyPinsTests(TestCase):
    def test_cold_ffxiv_quest_import_requires_exact_package_initializer_pin(self):
        initializer = 'questlog_ffxiv_journeys/__init__.py'
        self.assertTrue(pins.allowed('ffxiv', initializer))
        self.assertFalse(pins.allowed('err', initializer))
        self.assertFalse(pins.allowed('ffxiv', 'questlog_ffxiv_journeys/views.py'))

        db = Mock()
        db.execute.return_value.scalar_one.return_value = '{"files":[]}'
        for dependencies in ([], [{'path': initializer}]):
            with (patch.object(pins, 'scoped_manifest', return_value={'files': dependencies}),
                  patch('sys.addaudithook') as hook):
                pins.install_worker_guard(db, 'ffxiv')
            check = hook.call_args.args[0]
            if dependencies:
                check('open', (str(pins.ROOT / initializer),))
            else:
                with self.assertRaises(Denied):
                    check('open', (str(pins.ROOT / initializer),))
            with self.assertRaises(Denied):
                check('open', (str(pins.ROOT / 'questlog_ffxiv_journeys/views.py'),))

    def test_ffxiv_quest_worker_requires_pinned_read_only_catalog_and_duty_links(self):
        db = Mock()
        db.execute.return_value.scalar_one.return_value = '{"files":[]}'
        catalog = pins.ROOT / pins.FFXIV_QUEST_CATALOG
        links = pins.ROOT / pins.FFXIV_QUEST_LINKS
        for dependencies in ([], [{'path': pins.FFXIV_QUEST_CATALOG}, {'path': pins.FFXIV_QUEST_LINKS}]):
            with (patch.object(pins, 'scoped_manifest', return_value={'files': dependencies}),
                  patch('sys.addaudithook') as hook):
                pins.install_worker_guard(db, 'ffxiv')
            check = hook.call_args.args[0]
            reads = [('sqlite3.connect', (catalog.as_uri() + '?mode=ro',)), ('open', (str(links),))]
            if dependencies:
                for event, arguments in reads:
                    check(event, arguments)
            else:
                for event, arguments in reads:
                    with self.assertRaises(Denied):
                        check(event, arguments)
            for value in (catalog.as_uri(), catalog.as_uri() + '?mode=rw', ':memory:'):
                with self.assertRaises(Denied):
                    check('sqlite3.connect', (value,))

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
