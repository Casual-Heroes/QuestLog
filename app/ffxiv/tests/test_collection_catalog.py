import json
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory

from django.http import Http404
from django.test import RequestFactory, SimpleTestCase, override_settings

from app.ffxiv import collection_catalog
from app.ffxiv.header_search import _collection_results
from app.ffxiv.views_collection_catalog import collection_entry, collections_page


class CollectionCatalogTests(SimpleTestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.path = Path(folder) / 'collections.sqlite3'
        self.enterContext(override_settings(FFXIV_COLLECTION_CATALOG_PATH=self.path))
        with sqlite3.connect(self.path) as db:
            db.executescript("""
                CREATE TABLE collectibles(category TEXT, id INTEGER, name TEXT, search_name TEXT, payload TEXT);
                CREATE TABLE collection_items(category TEXT, id INTEGER, item_id INTEGER, name TEXT, relation TEXT);
                CREATE TABLE contained_items(container_id INTEGER, item_id INTEGER, name TEXT, jobs TEXT);
                INSERT INTO collection_items VALUES ('minions', 79, 7558, 'Wind-up Moogle', 'unlock');
                INSERT INTO contained_items VALUES (35957, 23586, 'Omega Shoes of Fending', 'PLD WAR');
            """)
            for category, record in (
                ('minions', {'name': 'Wind-up Moogle', 'id': 79, 'description': '<script>bad</script>',
                             'tradeable': False, 'verminion': {'hp': 470},
                             'sources': [{'type': 'Premium', 'text': "A Realm Reborn Collector's Edition"}]}),
                ('mounts', {'name': 'Test mount', 'id': 79}),
            ):
                db.execute('INSERT INTO collectibles VALUES (?, ?, ?, ?, ?)',
                           (category, record['id'], record['name'], record['name'].lower(), json.dumps(record)))

    def request(self, path, parameters=None):
        request = RequestFactory().get(path, parameters or {})
        request.session = {}
        return request

    def test_exact_links_and_missing_catalog(self):
        page = collections_page(self.request('/ffxiv/collections/minions/', {'q': 'moogle'}), 'minions')
        self.assertContains(page, '/ffxiv/collections/minions/79/')
        self.assertNotContains(page, 'Test mount')
        request = self.request('/ffxiv/collections/minions/79/')
        page = collection_entry(request, 'minions', 79)
        self.assertContains(page, '/ffxiv/items/7558/')
        self.assertContains(page, 'Lord of Verminion')
        self.assertContains(page, '&lt;script&gt;bad&lt;/script&gt;')
        self.assertNotContains(page, 'Test mount')
        with self.assertRaises(Http404):
            collection_entry(request, 'minions', 999)
        self.path.unlink()
        self.assertContains(collection_entry(request, 'minions', 79), 'temporarily unavailable', status_code=503)

    def test_item_unlocks_and_container_contents_are_separate(self):
        self.assertEqual(collection_catalog.item_relationships(7558), (
            [{'category': 'minions', 'id': 79, 'name': 'Wind-up Moogle'}], [],
        ))
        self.assertEqual(collection_catalog.item_relationships(35957), (
            [], [{'item_id': 23586, 'name': 'Omega Shoes of Fending', 'jobs': 'PLD WAR'}],
        ))
        owned = [{'name': 'Wind-up Moogle'}, {'name': 'Unknown minion'}]
        collection_catalog.add_public_profile_links('minions', owned)
        self.assertEqual(owned[0]['url'], '/ffxiv/collections/minions/79/')
        self.assertNotIn('url', owned[1])

    def test_header_collectible_search_uses_literal_terms_and_stable_rank(self):
        with sqlite3.connect(self.path) as db:
            db.executemany('INSERT INTO collectibles (category, id, name, search_name) VALUES (?, ?, ?, ?)', [
                ('minions', 80, "Moogle's 50%_Token", "moogle's 50%_token"),
                ('minions', 81, 'Moogle', 'moogle'),
            ])
        self.assertEqual([row['label'] for row in _collection_results('moogle', 2)], [
            'Moogle', "Moogle's 50%_Token",
        ])
        self.assertEqual(_collection_results("Moogle's 50%_", 3)[0]['url'], '/ffxiv/collections/minions/80/')
        self.assertEqual(_collection_results('%_missing', 3), [])
