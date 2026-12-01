import json
from contextlib import contextmanager
from inspect import unwrap
from types import SimpleNamespace
from unittest.mock import Mock, patch

import requests
from django.core.cache import cache
from django.test import RequestFactory, SimpleTestCase, override_settings
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.ffxiv.models import WebFfxivCharacter, WebFfxivRelicProgress
from app.ffxiv.views_ffxiv_triad import CARD_CACHE_KEY, api_triad_cards
from app.ffxiv.views_relics import RELIC_SERIES, ffxiv_relics, relic_collection, relic_item_reference
from app.questlog_web.models import WebUser


class RelicProgressTests(SimpleTestCase):
    def test_saves_next_stage_per_character_and_job(self):
        engine = create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        for model in (WebUser, WebFfxivCharacter, WebFfxivRelicProgress):
            model.__table__.create(engine)

        @contextmanager
        def session():
            with Session(engine) as db, db.begin():
                yield db

        with session() as db:
            for user_id in (1, 2):
                db.add(WebUser(id=user_id, username=f'relic-{user_id}', created_at=1, updated_at=1))
                db.add(WebFfxivCharacter(
                    id=user_id, user_id=user_id, lodestone_id='6965218',
                    character_name=f'Character {user_id}', world='Halicarnassus',
                    datacenter='Dynamis', created_at=1, updated_at=1,
                ))

        factory = RequestFactory()

        def view(user_id, method, values):
            request = getattr(factory, method)('/ffxiv/tools/relics/', values)
            request.session = {}
            request.web_user = SimpleNamespace(id=user_id, username=f'relic-{user_id}')
            return unwrap(ffxiv_relics)(request)

        armor_record = {'id': 24087, 'name': 'Elemental Helm of Fending', 'category': 'Head', 'item_level': 380}
        with (
            patch('app.ffxiv.views_relics.get_db_session', session),
            patch('app.ffxiv.views_relics._item_details',
                  side_effect=lambda ids: {24087: armor_record} if 24087 in ids else {}),
        ):
            self.assertEqual(view(2, 'post', {'character': 1, 'job': 'RDM', 'stage': 4}).status_code, 400)
            self.assertEqual(view(1, 'post', {'character': 1, 'job': 'RDM', 'stage': 1}).status_code, 302)
            self.assertContains(view(1, 'get', {'job': 'RDM', 'saved': 1}), 'Well-oiled')
            self.assertContains(view(1, 'get', {'job': 'PLD'}), 'Make It a Manderville')
            self.assertContains(view(2, 'get', {'job': 'RDM'}), 'Make It a Manderville')
            self.assertEqual(view(1, 'post', {'character': 1, 'job': 'RDM', 'stage': 4}).status_code, 302)
            self.assertContains(view(1, 'get', {'job': 'RDM'}), 'Relic complete')
            self.assertEqual(view(1, 'post', {'character': 1, 'series': 'phantom', 'job': 'RDM', 'stage': 5}).status_code, 302)
            self.assertEqual(view(1, 'post', {'character': 1, 'series': 'zodiac', 'job': 'RDM', 'stage': 1}).status_code, 400)
            self.assertContains(view(1, 'get', {'series': 'phantom', 'job': 'RDM'}), 'Relic complete')
            self.assertContains(view(1, 'get', {'job': 'RDM'}), 'Relic complete')

            armor = {'character': 1, 'series': 'armor-4-5', 'item': 24087}
            self.assertEqual(view(1, 'post', {**armor, 'item': 1675, 'stage': 1}).status_code, 400)
            self.assertEqual(view(1, 'post', {**armor, 'stage': 1}).status_code, 302)
            detail = view(1, 'get', armor)
            self.assertContains(detail, 'Mark as uncollected')
            self.assertContains(detail, 'href="/ffxiv/items/24087/"')
            self.assertNotContains(detail, 'Augmented Bozjan Armor')
            self.assertNotContains(detail, 'Augmented Law')
            self.assertNotContains(view(2, 'get', armor), 'Mark as uncollected')
            excluded = {'character': 1, 'series': 'armor-5-3', 'item': 31358}
            self.assertEqual(view(1, 'post', {**excluded, 'stage': 1}).status_code, 400)
            with session() as db:
                db.add(WebFfxivRelicProgress(character_id=1, series='item-15181', job='ITEM', completed_stages=1))
                db.add(WebFfxivRelicProgress(character_id=1, series='item-31358', job='ITEM', completed_stages=1))
            collection = relic_collection(1)
            self.assertEqual((collection['collected'], collection['total']), (10, 1159))
            self.assertEqual({group['id'] for group in collection['groups']}, set(RELIC_SERIES))
            phantom = next(group for group in collection['groups'] if group['id'] == 'phantom')
            self.assertEqual(phantom['collected'], 5)
            self.assertEqual(relic_collection(2)['collected'], 0)
            self.assertEqual(view(1, 'post', {**armor, 'stage': 0}).status_code, 302)
            self.assertContains(view(1, 'get', armor), 'Mark collected')
            self.assertEqual(relic_collection(1)['collected'], 9)
            with session() as db:
                self.assertEqual(db.get(WebFfxivRelicProgress, (1, 'item-31358', 'ITEM')).completed_stages, 1)

    def test_canonical_weapon_paths_include_all_expansions_and_paladin_offhands(self):
        series = ('zodiac', 'anima', 'eureka', 'resistance', 'manderville', 'phantom')
        self.assertEqual([RELIC_SERIES[key]['expansion'] for key in series], list(range(2, 8)))
        for key in series:
            with self.subTest(key=key):
                self.assertTrue(all(len(stage) == 2 for stage in RELIC_SERIES[key]['jobs']['PLD']))

    def test_only_combat_relic_paths_have_collection_and_item_links(self):
        self.assertEqual(set(RELIC_SERIES), {
            'zodiac', 'anima', 'eureka', 'resistance', 'manderville', 'phantom',
            *(f'armor-4-{stage}' for stage in range(1, 8)),
        })
        self.assertIn('series=armor-4-5', relic_item_reference(None, 24087)['tracker_url'])
        for item_id in (31358, 32758, 47758, 51811, 45591, 17742, 17743):
            with self.subTest(item_id=item_id):
                self.assertIsNone(relic_item_reference(None, item_id))


@override_settings(CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}})
class TriadCatalogTests(SimpleTestCase):
    def test_catalog_survives_provider_failure_after_a_successful_load(self):
        request = RequestFactory().get('/api/ffxiv/triad/cards/')
        cache.delete_many([CARD_CACHE_KEY, f'{CARD_CACHE_KEY}:retry'])
        with patch('app.ffxiv.views_ffxiv_triad.requests.get') as get:
            get.return_value = Mock()
            get.return_value.json.return_value = {'results': [{'id': 1, 'name': 'Dodo', 'stars': 1}]}
            response = api_triad_cards(request)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(json.loads(response.content)['cards'][0]['id'], 1)
            cache.set(CARD_CACHE_KEY, {**cache.get(CARD_CACHE_KEY), 'refresh_after': 0})
            get.side_effect = requests.Timeout
            stale = api_triad_cards(request)
            self.assertEqual(stale.content, response.content)
            cache.delete(CARD_CACHE_KEY)
            self.assertEqual(api_triad_cards(request).status_code, 503)
