import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase, override_settings
from sqlalchemy import Column, Integer, MetaData, String, Table, create_engine

from app.ffxiv import item_catalog
from app.ffxiv.job_icons import job_icon_url
from app.questlog_web import wiki_search


class FfxivSearchIconTests(SimpleTestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        path = directory / 'ffxiv-test.sqlite3'
        self.enterContext(override_settings(FFXIV_ITEM_CATALOG_PATH=path, FFXIV_COLLECTION_CATALOG_PATH=path))
        schema = MetaData()
        items = Table('items', schema, Column('id', Integer), Column('name', String),
                      Column('search_name', String), Column('category', String), Column('icon', String))
        metadata = Table('metadata', schema, Column('key', String), Column('value', String))
        collectibles = Table('collectibles', schema, Column('id', Integer), Column('name', String),
                             Column('search_name', String), Column('category', String), Column('payload', String))
        self.texture = 'ui/icon/024000/024018.tex'
        self.mount_icon = 'https://ffxivcollect.com/images/mounts/small/1.webp'
        engine = create_engine(f'sqlite:///{path}')
        self.addCleanup(engine.dispose)
        schema.create_all(engine)
        with engine.begin() as db:
            db.execute(metadata.insert(), [{'key': key, 'value': value} for key, value in (
                ('format', '1'), ('version', 'search-fixture'), ('patch', '7.58'), ('items', '2'),
            )])
            db.execute(items.insert(), [
                dict(id=1, name='Pasta Ortolano', search_name='pasta ortolano', category='Meal', icon=self.texture),
                dict(id=2, name='Pasta Sample', search_name='pasta sample', category='Meal', icon=''),
            ])
            db.execute(collectibles.insert(), [
                dict(id=1, name='Example Mount', search_name='example mount', category='mounts',
                     payload=json.dumps({'icon': self.mount_icon})),
                dict(id=2, name='Example Minion', search_name='example minion', category='minions', payload='{'),
            ])
        self.enterContext(patch("app.ffxiv.header_search.quest_directory.browse", return_value={"results": []}))
        self.enterContext(patch("app.ffxiv.header_search.quest_directory.catalog",
                                return_value=({}, {}, [], [], {}, {})))
        wiki_search.clear_search_caches()
        self.addCleanup(wiki_search.clear_search_caches)

    def search(self, query):
        request = RequestFactory().get('/api/wiki/search/', {'game': 'ffxiv', 'q': query})
        request.session = {}
        with (patch("app.ffxiv.header_search._duty_and_zone_results", return_value=[]),
              patch("app.ffxiv.header_search.community_results", return_value=[])):
            response = wiki_search.api_wiki_search(request)
        self.assertEqual(response.status_code, 200)
        return {row['label']: row['icon_url'] for row in json.loads(response.content)['results']}

    def test_item_results_include_the_catalog_icon_when_present(self):
        self.assertEqual(self.search('Pasta'), {
            'Pasta Ortolano': item_catalog.icon_url(self.texture, 'search-fixture'),
            'Pasta Sample': None,
        })

    def test_collection_results_include_icons_and_tolerate_old_payloads(self):
        self.assertEqual(self.search('Example'), {
            'Example Mount': self.mount_icon,
            'Example Minion': None,
        })

    def test_beastmaster_unlock_and_quest_include_the_official_job_icon(self):
        quest = dict(id=71026, name="Strangers in the Wood", genre="Beastmaster Quests",
                     verified_job_unlock={"job": "BST"})
        catalog = ({}, {71026: ({}, quest, "")}, [], [], {"BST": "Beastmaster"}, {})
        with (patch("app.ffxiv.header_search.quest_directory.browse", return_value={"results": [quest]}),
              patch("app.ffxiv.header_search.quest_directory.catalog", return_value=catalog)):
            self.assertEqual(self.search("Beastmaster"), {
                "Beastmaster": job_icon_url("bst"),
                "Strangers in the Wood": job_icon_url("bst"),
            })

    def test_external_artwork_is_limited_to_ffxiv_catalog_endpoints(self):
        ffxiv = wiki_search.WIKI_SOURCES['ffxiv']
        err = wiki_search.WIKI_SOURCES['err']
        for source, icon in (
            (err, self.mount_icon),
            (err, job_icon_url("bst")),
            (ffxiv, "https://lds-img.finalfantasyxiv.com/h/_/unlisted.png"),
            (ffxiv, 'https://unrelated.example/images/1.webp'),
            (ffxiv, 'https://ffxivcollect.com/images/../other.webp'),
            (ffxiv, 'https://v2.xivapi.com/another-endpoint'),
        ):
            with self.subTest(game=source.game_id, icon=icon):
                row = wiki_search._result(source, label='Test', kind='Item', url='/ffxiv/items/1/', icon_url=icon)
                self.assertIsNone(row['icon_url'])
