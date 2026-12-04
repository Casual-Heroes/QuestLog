from contextlib import nullcontext
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.discovery_library.views_discovery import _lfg_game_condition
from app.ffxiv.community_preview import build_community_preview
from app.lfg.lfg_schema import FFXIV_GAME_NAMES
from app.lfg.lfg_service import list_forming_groups
from app.models import Base
from app.questlog_web.models import (
    WebCommunity, WebCommunityPost, WebLFGGroup, WebLFGMember, WebPost, WebUser, WebUserBlock,
)


class FfxivCommunityPreviewTests(SimpleTestCase):
    def setUp(self):
        engine = create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine, tables=[
            model.__table__ for model in (
                WebUser, WebUserBlock, WebCommunity, WebLFGGroup, WebLFGMember, WebPost, WebCommunityPost,
            )
        ])
        self.db = Session(engine)
        self.addCleanup(self.db.close)
        self.now = 1_800_000_000

    def add(self, model, **values):
        for field in ('created_at', 'updated_at'):
            if field in model.__table__.columns:
                values.setdefault(field, self.now)
        entry = model(**values)
        self.db.add(entry)
        self.db.flush()
        return entry

    def preview(self, viewer=None, limit=3):
        self.db.commit()
        with (
            patch('app.ffxiv.community_preview.get_db_session', return_value=nullcontext(self.db)),
            patch('app.ffxiv.community_preview.time.time', return_value=self.now),
        ):
            return build_community_preview(viewer, limit=limit)

    def test_visible_groups_posts_dedup_and_remaining_roles(self):
        player = self.add(WebUser, username='public')
        viewer = self.add(WebUser, username='viewer')
        blocked = self.add(WebUser, username='blocked')
        hidden = self.add(WebUser, username='hidden', allow_discovery=False)
        self.add(WebUserBlock, blocker_id=blocked.id, blocked_id=viewer.id)
        public_fc = self.add(WebCommunity, name='Public FC', owner_id=player.id, allow_discovery=True)
        private_fc = self.add(WebCommunity, name='Private FC', owner_id=player.id, allow_discovery=False)

        def group(title, *, game='Final Fantasy XIV Online', owner=player, **kwargs):
            return self.add(WebLFGGroup, title=title, game_name=game, creator_id=owner.id, **kwargs)

        raid = group('Saturday raid', scheduled_time=self.now + 900, group_size=8, current_size=2,
                     use_roles=True, tanks_needed=1, healers_needed=2, share_token='raid1234')
        self.add(WebLFGMember, group_id=raid.id, user_id=player.id, joined_at=self.now, role='tank')
        self.add(WebLFGMember, group_id=raid.id, user_id=viewer.id, joined_at=self.now, role='healer')
        group('Fishing', scheduled_time=self.now + 1200, game='FFXIV')
        group('Old raid', scheduled_time=self.now - 1)
        private_raid = group('Private raid', community_id=private_fc.id)
        group('Unlisted raid', allow_network_discovery=False)
        group('Blocked raid', owner=blocked)
        group('Full raid', group_size=4, current_size=4)
        group('Other game', game='Elden Ring')

        def post(public_id, *, owner=player, **kwargs):
            return self.add(WebPost, public_id=public_id, author_id=owner.id, game_tag_name='FFXIV', **kwargs)

        post('headline', content='Welcome to Eorzea')
        post('raid-repost', lfg_group_id=raid.id, post_type='lfg_group')
        post('private-repost', lfg_group_id=private_raid.id, post_type='lfg_group')
        post('blocked-post', owner=blocked)
        post('undiscoverable', owner=hidden)
        post('hidden-post', is_hidden=True)
        self.add(WebCommunityPost, community_id=public_fc.id, author_id=player.id,
                 content='Public FC guide', created_at=self.now + 2, game_tag_name='Final Fantasy XIV')
        self.add(WebCommunityPost, community_id=private_fc.id, author_id=player.id,
                 content='Private FC guide', game_tag_name='FFXIV')
        self.add(WebCommunityPost, community_id=public_fc.id, author_id=player.id, lfg_group_id=raid.id,
                 content='Second raid repost', created_at=self.now + 3, game_tag_name='FFXIV')

        preview = self.preview(viewer)
        self.assertFalse(preview.get('unavailable'))
        self.assertEqual([entry['title'] for entry in preview['groups']], ['Saturday raid', 'Fishing'])
        self.assertEqual(preview['groups'][0]['roles'], [{'label': 'Healer', 'count': 1}])
        self.assertEqual(preview['groups'][0]['url'], '/lfg/raid1234/')
        self.assertEqual([post_card['excerpt'] for post_card in preview['posts']],
                         ['Public FC guide', 'Welcome to Eorzea'])
        self.assertIn('Final Fantasy XIV Online', parse_qs(urlparse(preview['groups_url']).query)['game'])
        games = {record.game_name for record in self.db.query(WebLFGGroup).filter(
            _lfg_game_condition(['Final Fantasy XIV Online']),
        )}
        self.assertEqual(games, {'Final Fantasy XIV Online', 'FFXIV'})
        self.assertIn('ffxiv', parse_qs(urlparse(preview['posts_url']).query)['game'])
        self.assertEqual(len(self.preview(viewer, limit=1)['posts']), 1)

    def test_guest_home_and_unlinked_or_linked_character_have_preview(self):
        user = self.add(WebUser, username='public')
        self.add(WebPost, public_id='public-post', author_id=user.id, game_tag_name='FFXIV', content='Hello Eorzea')
        preview = self.preview()
        rf = RequestFactory()
        for template, character in (
            ('ffxiv.html', None),
            ('questlog_web/ffxiv_collection.html', None),
            ('questlog_web/ffxiv_collection.html', {'lodestone_id': '123', 'character_name': 'Test Character'}),
        ):
            request = rf.get('/')
            html = render_to_string(template, {'community_preview': preview, 'character': character}, request=request)
            self.assertIn('Hello Eorzea', html)
            self.assertIn('/post/public-post/', html)
            self.assertIn('No public FFXIV groups are recruiting right now.', html)
        self.assertIn('data-xiv-section="overview"', html.split('Groups forming', 1)[0])
        for overview_section in ('id="xiv-sheet-grid"', 'xiv-sheet-totals'):
            self.assertLess(html.index(overview_section), html.index('Groups forming'))

    def test_party_finder_search_filters_by_title_game_and_visibility(self):
        player = self.add(WebUser, username='public')
        for title, game, public in (
            ('Saturday raid', 'FFXIV', True),
            ('Sunday trial', 'FFXIV', True),
            ('Saturday private', 'FFXIV', False),
            ('Saturday from another game', 'Elden Ring', True),
        ):
            self.add(WebLFGGroup, title=title, game_name=game, creator_id=player.id,
                     allow_network_discovery=public)
        groups = list_forming_groups(
            self.db, game_names=FFXIV_GAME_NAMES, blocked_ids=set(),
            now=self.now, limit=10, title_query='Saturday',
        )
        self.assertEqual([group.title for group in groups], ['Saturday raid'])
