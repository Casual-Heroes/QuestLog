import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase, override_settings
from django.urls import resolve
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.alfador_ai.research_sessions_schema import releases

from app.alfador_ai import ffxiv_research, research_broker
from app.alfador_ai.protocol import Denied
from app.ffxiv import quest_directory
from app.ffxiv.views_quest_catalog import quests_page


class QuestDirectoryTests(SimpleTestCase):
    def setUp(self):
        folder = TemporaryDirectory(dir=os.environ.get('TMPDIR'))
        self.addCleanup(folder.cleanup)
        database = Path(folder.name) / 'quests.sqlite3'
        duties = Path(folder.name) / 'duty-links.tsv'
        duties.write_text(
            'fixture\nquest_id\tduty_id\tkind\trelationship\tname\n'
            '1\t55\tdungeon\trelated\tFixture Dungeon\n'
            '2\t66\talliance-raid\tunlock\tFixture Alliance Raid\n'
        )
        self.enterContext(override_settings(FFXIV_QUEST_CATALOG_PATH=database))
        self.enterContext(patch.object(quest_directory, 'DUTY_LINKS', duties))
        with sqlite3.connect(database) as db:
            db.executescript('''
                CREATE TABLE quests(id INTEGER PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            ''')
            db.executemany('INSERT INTO metadata VALUES (?, ?)', (
                ('patch', 'fixture'), ('source_revision', 'fixture'), ('journal_sha256', 'fixture'),
            ))
            for identity, title, requirement, genre in (
                (1, 'Dungeon Quest', 'GLA', 'Seventh Umbral Era'),
                (2, 'Alliance Quest', 'RDM', 'Crystal Tower Quests'),
                (3, 'Gathering Quest', 'BTN', 'Botanist Quests'),
                (4, 'Crafting Quest', 'CRP, LTW, WVR', 'Daily Quests'),
                (71026, 'Strangers in the Wood', 'Disciples of War or Magic', 'Beastmaster Quests'),
            ):
                data = {'id': identity, 'name': title, 'genre': genre, 'class_requirement': requirement,
                        'level': 50, 'location': {'area': 'New Gridania', 'x': 11.8, 'y': 13.7},
                        'steps': [{'text': 'Travel.', 'locations': [{'area': 'Central Shroud'}]}]}
                db.execute('INSERT INTO quests VALUES (?, ?)', (identity, json.dumps(data)))
        self.addCleanup(quest_directory._index.cache_clear)

    def test_category_job_duty_and_zone_filters(self):
        for category, expected in (
            ('class', [1]), ('job', [2, 71026]), ('crafting', [4]), ('gathering', [3]),
            ('alliance-raid', [2]), ('main-scenario', [1]), ('dungeon', [1]),
        ):
            rows = quest_directory.browse(category=category, zone='central shroud')['results']
            self.assertEqual([row['id'] for row in rows], expected)
        self.assertEqual(quest_directory.browse(job='BST')['results'][0]['id'], 71026)
        duty = quest_directory.browse(duty_id=55)['results'][0]['duties'][0]
        self.assertEqual(duty['relationship'], 'related')
        self.assertEqual(quest_directory.browse(q='fixture alliance raid')['results'][0]['id'], 2)

    def test_web_route_reuses_comboboxes_and_links_to_existing_walkthrough(self):
        self.assertIs(resolve('/ffxiv/quests/').func, quests_page)
        request = RequestFactory().get('/ffxiv/quests/', {'job': 'BST'})
        request.session = {}
        result = quests_page(request)
        self.assertContains(result, 'data-xiv-combobox\n', count=5)
        self.assertContains(result, 'href="/ffxiv/quests/71026/"')
        self.assertNotContains(result, 'Alliance Quest')
        self.assertContains(result, 'value="BST" selected')

    def test_core_contract_uses_questlog_snapshot_and_rejects_arbitrary_inputs(self):
        listing = ffxiv_research.read_public(None, 'ffxiv-quest-search', {'job': 'BST'})
        self.assertEqual(listing['data']['results'][0]['id'], 71026)
        record = ffxiv_research.read_public(None, 'ffxiv-quest-record', {'quest_id': 71026})
        self.assertEqual(record['catalog_schema'], 'questlog.ffxiv-quest-catalog.v1')
        self.assertEqual(record['patch_identity'], 'fixture')
        self.assertEqual(record['data']['steps'][0]['text'], 'Travel.')
        self.assertEqual(record['data']['verified_job_unlock']['location']['y'], 13.6)
        self.assertIsNone(record['personal_progress'])
        for arguments in ({'quest_id': 0}, {'quest_id': 71026.0}, {'quest_id': 71026, 'owner_id': 1}):
            with self.assertRaises(Denied):
                ffxiv_research.read_public(None, 'ffxiv-quest-record', arguments)
        with self.assertRaises(Denied) as missing:
            ffxiv_research.read_public(None, 'ffxiv-quest-record', {'quest_id': 999})
        self.assertEqual((missing.exception.code, missing.exception.status), ('public_record_not_found', 404))
        validator = research_broker.execute_validator()
        for operation, arguments in (
            ('ffxiv-quest-search', {'category': 'dungeon', 'duty_id': 55}),
            ('ffxiv-quest-record', {'quest_id': 71026}),
        ):
            validator.validate({'session_id': 'A' * 43, 'call_key': 'B' * 43,
                                'operation': operation, 'arguments': arguments})
        engine = create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        releases.create(engine)
        with Session(engine) as registry:
            self.assertFalse(research_broker.game_allowed(registry, 'ffxiv', 'public'))
