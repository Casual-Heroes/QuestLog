import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase, override_settings
from django.urls import reverse

from app.ffxiv.header_search import _item_results
from app.ffxiv.item_catalog import link_equipped_items
from app.ffxiv.management.commands.index_ffxiv_duty_sources import duty_rewards
from app.ffxiv.management.commands.index_ffxiv_shop_prices import special_costs
from app.ffxiv.views_item_catalog import item_detail_api, item_list_api, item_page, items_page


class FfxivItemCatalogTests(SimpleTestCase):
    def setUp(self):
        self.temp_dir = TemporaryDirectory(dir=os.environ.get('TMPDIR'))
        self.addCleanup(self.temp_dir.cleanup)
        path = Path(self.temp_dir.name) / 'item-catalog.sqlite3'
        self.enterContext(override_settings(FFXIV_ITEM_CATALOG_PATH=path))
        with sqlite3.connect(path) as db:
            db.executescript('''
                CREATE TABLE metadata(key TEXT, value TEXT);
                CREATE TABLE items(id INTEGER, name TEXT, search_name TEXT, category_id INTEGER,
                    category TEXT, icon TEXT, item_level INTEGER, payload TEXT);
            ''')
            db.executemany('INSERT INTO metadata VALUES (?, ?)', [
                ('format', '1'), ('version', 'test-pin'), ('patch', '7.58'), ('items', '2'),
            ])
            for item_id, name, category in [(1, 'Fire Shard', 'Crystal'), (2, 'Lar Rapier', "Red Mage's Arm")]:
                level = 645 if item_id == 2 else 1
                payload = {'id': item_id, 'name': name, 'category': category, 'icon': '', 'item_level': level,
                           'equip_level': 92 if item_id == 2 else 0,
                           'description': '<script>unsafe</script>', 'stats': {'Physical damage': 120}}
                db.execute('INSERT INTO items VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                           (item_id, name, name.casefold(), item_id, category, '', level, json.dumps(payload)))
        self.request = RequestFactory()
        self.path = path

    def test_name_id_and_category_use_the_same_catalog(self):
        for params in ({'q': 'lar RAPier'}, {'q': '2'}, {'category': '2'}):
            response = item_list_api(self.request.get('/api/ffxiv/items/', params))
            self.assertEqual(response.status_code, 200)
            self.assertEqual([item['id'] for item in json.loads(response.content)['items']], [2])
        self.assertEqual(reverse('ffxiv_item', args=[2]), '/ffxiv/items/2/')
        self.assertEqual(json.loads(item_detail_api(self.request.get('/'), 2).content)['item']['name'], 'Lar Rapier')

    def test_missing_catalog_and_missing_item_are_distinct(self):
        self.assertEqual(item_detail_api(self.request.get('/'), 999).status_code, 404)
        self.path.unlink()
        self.assertEqual(item_list_api(self.request.get('/')).status_code, 503)

    def test_header_item_search_ranks_names_and_matches_punctuation_literally(self):
        with sqlite3.connect(self.path) as db:
            db.executemany('INSERT INTO items (id, name, search_name, category) VALUES (?, ?, ?, ?)', [
                (10, 'A Lar Rapier', 'a lar rapier', 'Weapon'),
                (11, 'Lar Rapier Replica', 'lar rapier replica', 'Weapon'),
                (12, "Smith's 50%_Token", "smith's 50%_token", 'Token'),
            ])
        self.assertEqual([row['label'] for row in _item_results('Lar Rapier', 2)], [
            'Lar Rapier', 'Lar Rapier Replica',
        ])
        self.assertEqual(_item_results('2', 5)[0]['url'], '/ffxiv/items/2/')
        self.assertEqual([row['label'] for row in _item_results("Smith's 50%_", 5)], ["Smith's 50%_Token"])
        self.assertEqual(_item_results('%_missing', 5), [])

    def test_equipped_links_require_one_exact_catalog_record(self):
        with sqlite3.connect(self.path) as db:
            db.execute("""INSERT INTO items
                          SELECT 3, name, search_name, category_id, category, icon, 660, payload
                          FROM items WHERE id = 2""")
        gear = [
            {'name': 'Lar Rapier', 'item_level': 645},
            {'name': 'Lar Rapier', 'item_level': 999},
            {'name': 'Lar Rapier'},
            {'name': 'Rapier', 'item_level': 645},
            {'slot': 'Main hand'},
        ]
        self.assertEqual([item.get('catalog_id') for item in link_equipped_items(gear)],
                         [2, None, None, None, None])
        self.assertNotIn('catalog_id', gear[0])
        self.path.unlink()
        self.assertEqual(link_equipped_items(gear), gear)

    def test_sort_by_name_item_level_and_required_level_on_legacy_catalog(self):
        for sort, expected in (
            ('name', [1, 2]), ('name_desc', [2, 1]), ('item_level_desc', [2, 1]),
            ('item_level', [1, 2]), ('equip_level', [2, 1]), ('invalid', [1, 2]),
        ):
            with self.subTest(sort=sort):
                response = item_list_api(self.request.get('/', {'sort': sort}))
                self.assertEqual([row['id'] for row in json.loads(response.content)['items']], expected)

    def test_acquisition_sort_filter_and_item_sources(self):
        with sqlite3.connect(self.path) as db:
            db.execute('CREATE TABLE item_acquisition (item_id INTEGER, kind TEXT, name TEXT)')
            db.executemany('INSERT INTO item_acquisition VALUES (?, ?, ?)', [
                (1, 'quest', 'A test quest'), (2, 'vendor', 'A test vendor'),
                (2, 'vendor', 'A test vendor'),
            ])
        response = item_list_api(self.request.get('/', {'sort': 'source'}))
        self.assertEqual([row['id'] for row in json.loads(response.content)['items']], [2, 1])
        response = item_list_api(self.request.get('/', {'source_type': 'vendor'}))
        rows = json.loads(response.content)['items']
        self.assertEqual([row['id'] for row in rows], [2])
        self.assertEqual(rows[0]['source_labels'], ['Gil vendor'])
        detail = json.loads(item_detail_api(self.request.get('/'), 2).content)['item']
        self.assertEqual([row['name'] for row in detail['sources']], ['A test vendor'])

    def test_item_page_links_keep_sort_and_source_filter(self):
        with sqlite3.connect(self.path) as db:
            db.execute('CREATE TABLE item_acquisition (item_id INTEGER, kind TEXT, name TEXT)')
            db.executemany('INSERT INTO item_acquisition VALUES (?, ?, ?)', [
                (1, 'vendor', 'Test vendor'), (2, 'vendor', 'Another test vendor'),
            ])
        request = self.request.get('/ffxiv/items/', {'sort': 'item_level_desc', 'source_type': 'vendor'})
        request.session = {}
        with patch('app.ffxiv.item_catalog.PAGE_SIZE', 1):
            result = items_page(request)
        self.assertContains(result, 'sort=item_level_desc&amp;source_type=vendor&amp;page=2')

    def test_quest_reward_links_to_the_source_quest_id(self):
        with sqlite3.connect(self.path) as db:
            db.execute('CREATE TABLE item_acquisition (item_id INTEGER, kind TEXT, name TEXT, source_id INTEGER)')
            db.execute("INSERT INTO item_acquisition VALUES (2, 'quest', 'Taking the Red', 68112)")
        request = self.request.get('/ffxiv/items/2/')
        request.session = {}
        self.assertContains(item_page(request, 2), 'href="/ffxiv/quests/68112/">Taking the Red')
        result = json.loads(item_detail_api(request, 2).content)
        self.assertEqual(result['item']['sources'][0]['quest_id'], 68112)

    def test_item_description_is_plain_text(self):
        request = self.request.get('/ffxiv/items/2/')
        request.session = {}
        result = item_page(request, 2)
        self.assertContains(result, '&lt;script&gt;unsafe&lt;/script&gt;')
        self.assertNotContains(result, '<script>unsafe</script>')

    def test_item_page_and_api_show_complete_alternative_shop_costs(self):
        request = self.request.get('/ffxiv/items/2/')
        request.session = {}
        self.assertEqual(json.loads(item_detail_api(request, 2).content)['item']['shop_offers'], [])
        offers = [
            {'shop': 'Gil vendor', 'type': 'vendor', 'quantity': 1, 'high_quality': False, 'costs': [
                {'item_id': 1, 'name': 'Gil', 'amount': 1000},
            ]},
            {'shop': 'Exchange vendor', 'type': 'exchange', 'quantity': 2, 'high_quality': False, 'costs': [
                {'item_id': 28, 'name': 'Allagan Tomestone of Poetics', 'amount': 100},
                {'item_id': 25200, 'name': 'Exchange Token', 'amount': 2},
            ]},
        ]
        with sqlite3.connect(self.path) as db:
            db.execute('CREATE TABLE item_shop_offer (item_id INTEGER, offer TEXT)')
            db.executemany('INSERT INTO item_shop_offer VALUES (2, ?)', [(json.dumps(offer),) for offer in offers])
            db.execute('CREATE TABLE item_acquisition (item_id INTEGER, kind TEXT, name TEXT)')
            db.execute("INSERT INTO item_acquisition VALUES (2, 'exchange', 'Exchange vendor')")
        page = item_page(request, 2)
        for line in ('1,000 Gil', '100 Allagan Tomestone of Poetics', '2 Exchange Token', 'Receives 2',
                     'href="/ffxiv/items/28/"', 'href="/ffxiv/items/25200/"'):
            self.assertContains(page, line)
        self.assertNotContains(page, 'no verified acquisition source')
        self.assertNotContains(page, 'Trade-in requirements unavailable')
        self.assertCountEqual(json.loads(item_detail_api(request, 2).content)['item']['shop_offers'], offers)

    def test_shop_price_decodes_compact_currencies_and_requires_every_cost(self):
        offer = {'ItemCost@as(raw)': [2, 25200, 0], 'CurrencyCost': [100, 1, 0],
                 'CostType': [0, 0, 0], 'CollectabilityCost': [0, 100, 0]}
        names = {48: 'Mathematics', 33913: 'Crafter scrip', 25200: 'Token'}
        for mode, currency in ((2, 48), (16, 33913)):
            costs = special_costs(offer, 1769900, mode, {2: 48}, names)
            self.assertEqual(costs, [
                {'item_id': currency, 'name': names[currency], 'amount': 100},
                {'item_id': 25200, 'name': 'Token', 'amount': 1, 'minimum_collectability': 100},
            ])
        offer['CostType'][0] = 3
        self.assertEqual(special_costs(offer, 1769900, 16, {2: 48}, names)[0]['item_id'], 33913)
        self.assertEqual(special_costs(offer, 1769900, 0, {2: 48}, names), [])
        self.assertEqual(special_costs(offer, 1769900, 2, {2: 48}, {48: 'Mathematics'}), [])

    def test_relic_item_detail_uses_the_exact_tracker_stage_and_acquisition(self):
        with sqlite3.connect(self.path) as db:
            for item_id, name in ((38400, 'Manderville Sword'), (38420, 'Manderium Meteorite')):
                payload = {'id': item_id, 'name': name, 'icon': '', 'category': 'Test'}
                db.execute('INSERT INTO items VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                           (item_id, name, name.casefold(), 1, 'Test', '', 615, json.dumps(payload)))
        request = self.request.get('/ffxiv/items/38400/')
        request.session = {}
        page = item_page(request, 38400)
        self.assertContains(page, 'Make It a Manderville')
        self.assertContains(page, 'href="/ffxiv/items/38420/"')
        self.assertContains(page, '/ffxiv/tools/relics/?series=manderville&amp;job=PLD#relic-stage-1')
        self.assertNotContains(page, 'no verified acquisition source')
        detail = json.loads(item_detail_api(request, 38400).content)['item']
        self.assertEqual(detail['relic']['stage'], {'number': 1, 'total': 4, 'job': 'Paladin'})
        self.assertNotIn('relic', json.loads(item_detail_api(request, 38420).content)['item'])

    def test_catalog_pages_render_the_signed_in_questlog_shell(self):
        user = SimpleNamespace(id=12, username='catalog-tester', display_name='Catalog Tester')
        with (
            patch('app.questlog_web.helpers.get_web_user', return_value=user) as lookup,
            patch('app.questlog_web.helpers._apply_cached_web_user_navigation', return_value=True),
        ):
            for view, path, args, status in (
                (items_page, '/ffxiv/items/', (), 200),
                (item_page, '/ffxiv/items/2/', (2,), 200),
                (items_page, '/ffxiv/items/', (), 503),
                (item_page, '/ffxiv/items/2/', (2,), 503),
            ):
                with self.subTest(path=path, status=status):
                    if status == 503:
                        self.path.unlink(missing_ok=True)
                    request = self.request.get(path)
                    request.session = {
                        'web_user_id': user.id,
                        'hp_visit_last': datetime.now(timezone.utc).strftime('%Y-%m-%d'),
                    }
                    response = view(request, *args)
                    lookup.assert_called_with(request)
                    self.assertContains(response, 'id="nav-avatar-desktop"', status_code=status)
                    self.assertContains(response, 'Catalog Tester', status_code=status)
                    self.assertNotContains(response, 'class="ql-topbar-register', status_code=status)

    def test_catalog_browse_stays_public_for_guests(self):
        request = self.request.get('/ffxiv/items/')
        request.session = {}
        response = items_page(request)
        self.assertContains(response, 'class="ql-topbar-register')
        self.assertContains(response, 'Lar Rapier')

    def test_duty_loot_joins_only_unambiguous_title_and_category(self):
        def duty(row_id, title, type_id, type_name):
            return {'row_id': row_id, 'fields': {
                'Name': title, 'ContentType': {'row_id': type_id, 'fields': {'Name': type_name}},
            }}

        sources = {'2': [1, 2, 3, -1], '9': [1]}
        instances = {
            '1': {'id': 1, 'en': 'the Tam-Tara Deepcroft', 'contentType': 2},
            '2': {'id': 2, 'en': 'A raid with more than one ID', 'contentType': 5},
            '3': {'id': 3, 'en': 'the Tam-Tara Deepcroft', 'contentType': 4},
        }
        official = [
            duty(20, 'The Tam–Tara Deepcroft', 2, 'Dungeons'),
            duty(30, 'A raid with more than one ID', 5, 'Raids'),
            duty(31, 'A raid with more than one ID', 5, 'Raids'),
        ]
        self.assertEqual(list(duty_rewards(sources, instances, official, {2})), [
            (2, 'dungeon', 'The Tam–Tara Deepcroft', 20),
        ])

    def test_duty_filters_keep_shop_exchanges_separate(self):
        with sqlite3.connect(self.path) as db:
            db.executescript("""
                CREATE TABLE item_acquisition (item_id INTEGER, kind TEXT, name TEXT);
                CREATE TABLE item_duty_acquisition (item_id INTEGER, kind TEXT, name TEXT, duty_id INTEGER);
                INSERT INTO item_acquisition VALUES (2, 'exchange', 'Example Shop');
                INSERT INTO item_duty_acquisition VALUES (1, 'trial', 'Example Trial', 50);
            """)
        response = item_list_api(self.request.get('/', {'source_type': 'trial'}))
        self.assertEqual([row['id'] for row in json.loads(response.content)['items']], [1])
        response = item_list_api(self.request.get('/', {'sort': 'source'}))
        self.assertEqual([row['id'] for row in json.loads(response.content)['items']], [2, 1])
        trial = json.loads(item_detail_api(self.request.get('/'), 1).content)['item']['sources']
        self.assertEqual(trial[0]['duty_id'], 50)
        self.assertEqual(trial[0]['provider'], 'FFXIV Teamcraft')

    def test_named_duty_refines_source_type_and_survives_pagination(self):
        with sqlite3.connect(self.path) as db:
            db.executescript("""
                CREATE TABLE item_duty_acquisition (item_id INTEGER, kind TEXT, name TEXT, duty_id INTEGER);
                INSERT INTO item_duty_acquisition VALUES (1, 'dungeon', 'The Twinning', 655);
                INSERT INTO item_duty_acquisition VALUES (2, 'dungeon', 'The Dead Ends', 792);
                INSERT INTO item_duty_acquisition VALUES (2, 'trial', 'Example Trial', 50);
            """)
        for params, expected in (
            ({'source_type': 'dungeon', 'duty_id': '655'}, [1]),
            ({'duty_id': '792'}, [2]),
            ({'source_type': 'trial', 'duty_id': '792'}, []),
        ):
            with self.subTest(params=params):
                response = item_list_api(self.request.get('/', params))
                self.assertEqual([row['id'] for row in json.loads(response.content)['items']], expected)

        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO item_duty_acquisition VALUES (2, 'dungeon', 'The Twinning', 655)")
        request = self.request.get('/ffxiv/items/', {'source_type': 'dungeon', 'duty_id': '655'})
        request.session = {}
        with patch('app.ffxiv.item_catalog.PAGE_SIZE', 1):
            page = items_page(request)
        self.assertContains(page, '<option value="655" selected>The Twinning</option>', html=True)
        self.assertContains(page, 'source_type=dungeon&amp;duty_id=655&amp;page=2')
