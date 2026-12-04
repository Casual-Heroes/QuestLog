from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.urls import resolve, reverse
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.ffxiv.character_directory import directory_page, search_directory
from app.ffxiv.models import WebFfxivCharacter
from app.ffxiv.views_characters import (
    character_page, characters_page, public_character_data,
)
from app.questlog_web.models import WebUser, WebUserBlock

MODULE = 'app.ffxiv.views_characters'


@override_settings(
    RATELIMIT_ENABLE=False,
    CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}},
)
class CharacterDirectoryTests(SimpleTestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        self.addCleanup(self.engine.dispose)
        for model in (WebUser, WebUserBlock, WebFfxivCharacter):
            model.__table__.create(self.engine)
        self.factory = RequestFactory()
        self.viewer = SimpleNamespace(id=1, is_hidden=False, allow_discovery=True)
        with self.session() as db:
            for number in range(1, 5):
                db.add(WebUser(id=number, username=f'private-login-{number}', created_at=1, updated_at=1))
                db.add(WebFfxivCharacter(
                    user_id=number, lodestone_id='20020' if number in {2, 3} else str(number * 10010),
                    character_name=f'Player {number}', world='Halicarnassus' if number < 4 else 'Unicorn',
                    datacenter='Dynamis', free_company='Casual Heroes' if number < 4 else 'Other FC',
                    created_at=1, updated_at=1,
                ))

    @contextmanager
    def session(self):
        with Session(self.engine) as db, db.begin():
            yield db

    def test_existing_links_appear_without_a_separate_directory_table(self):
        with self.session() as db:
            rows, page, pages = directory_page(db, None, world='', free_company='', page=99)
            self.assertEqual([row['id'] for row in rows], ['10010', '20020', '40040'])
            self.assertEqual((page, pages), (1, 1))
            self.assertEqual(set(rows[0]), {'id', 'name', 'world', 'datacenter', 'avatar', 'free_company'})

    def test_directory_respects_visibility_blocks_and_filters(self):
        with self.session() as db:
            db.add(WebUserBlock(blocker_id=1, blocked_id=2, created_at=1))
            db.get(WebUser, 1).is_hidden = True
        with self.session() as db:
            rows, _, _ = directory_page(db, self.viewer, world='HALICARNASSUS', free_company='casual', page=1)
            self.assertEqual([row['name'] for row in rows], ['Player 3'])
            db.get(WebUser, 3).allow_discovery = False
            self.assertEqual(directory_page(db, self.viewer, world='Halicarnassus', free_company='', page=1)[0], [])
            rows, _, _ = directory_page(db, None, world='Unicorn', free_company='other', page=1)
            self.assertEqual([row['id'] for row in rows], ['40040'])
            db.get(WebUser, 4).is_disabled = True
            self.assertEqual(directory_page(db, None, world='Unicorn', free_company='', page=1)[0], [])

    def test_finder_reuses_public_lodestone_search(self):
        url = reverse('ffxiv_characters')
        req = self.factory.get(url, {'name': " Yoshi'p   Sampo ", 'world': 'halicarnassus'})
        hits = [{'lodestone_id': '20020', 'name': "Yoshi'p Sampo", 'world': 'Halicarnassus', 'avatar_url': ''}]
        with patch(f'{MODULE}.get_db_session', self.session), patch(f'{MODULE}.get_web_user', return_value=None), patch(
            f'{MODULE}.views_ffxiv._lodestone_search_characters', return_value=hits,
        ) as search, patch(f'{MODULE}.render', return_value=HttpResponse()) as render:
            characters_page(req)
        search.assert_called_once_with("Yoshi'p Sampo", 'halicarnassus')
        self.assertEqual(render.call_args.args[2]['results'], hits)
        self.assertEqual(len(render.call_args.args[2]['entries']), 3)
        self.assertEqual(resolve('/ffxiv/characters/20020/').func, character_page)

    def test_header_search_hides_private_and_blocked_profiles_and_companies(self):
        with self.session() as db:
            db.add(WebUserBlock(blocker_id=2, blocked_id=1, created_at=1))
            db.get(WebUser, 3).allow_discovery = False
            db.query(WebFfxivCharacter).filter_by(user_id=4).one().sync_status = 'private'
        with self.session() as db:
            people, _ = search_directory(db, self.viewer, 'Player', limit=10)
            self.assertEqual(people, [('10010', 'Player 1', 'Halicarnassus')])
            _, companies = search_directory(db, self.viewer, 'FC', limit=10)
            self.assertEqual(companies, [])
            _, companies = search_directory(db, self.viewer, 'Casual', limit=10)
            self.assertEqual(companies, [('Casual Heroes', 'Halicarnassus')])
            self.assertEqual(search_directory(db, self.viewer, '%%', limit=10), ([], []))

    def test_private_profile_cannot_use_previously_public_data(self):
        with patch(f'{MODULE}.views_ffxiv._lodestone_fetch_character', return_value={
            'character_name': 'Private Player', 'public_profile': {'private': True},
        }), patch(f'{MODULE}.cache.get') as get_cache:
            self.assertIsNone(public_character_data('20020'))
        get_cache.assert_not_called()

    def test_profile_renders_public_stats_using_lodestone_data(self):
        req = self.factory.get('/ffxiv/characters/20020/')
        req.session = {}
        profile = {'attributes': [{'label': 'Tenacity', 'value': '404'}],
                   'resources': [{'label': 'HP', 'value': 70974}], 'job_level': 92}
        with patch(f'{MODULE}.views_ffxiv._lodestone_fetch_character', return_value={
            'character_name': 'Public Player', 'public_profile': profile, 'active_job': 'Red Mage',
        }), patch(f'{MODULE}.get_web_user', return_value=None):
            response = character_page(req, '20020')
        self.assertContains(response, 'Tenacity')
        self.assertContains(response, '70974')
        self.assertContains(response, 'Level 92')
        self.assertContains(response, '?section=achievements')

    def test_private_profile_does_not_fetch_collections(self):
        request = self.factory.get('/ffxiv/characters/20020/', {'section': 'mounts'})
        with patch(f'{MODULE}.views_ffxiv._lodestone_fetch_character', return_value={
            'character_name': 'Private Player', 'public_profile': {'private': True},
        }), patch(f'{MODULE}.lodestone_profile.public_collectibles') as collectibles, patch(
            f'{MODULE}.get_web_user', return_value=None,
        ), patch(f'{MODULE}.render', return_value=HttpResponse()) as render:
            character_page(request, '20020')
        collectibles.assert_not_called()
        self.assertEqual(render.call_args.kwargs['status'], 404)
