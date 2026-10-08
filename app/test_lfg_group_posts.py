from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from app.questlog_web.lfg_service import (
    build_group_post_payload,
    lfg_feed_expires_at,
    lfg_feed_is_active,
    publish_group_creation_post,
    repost_group_to_feed,
)
from app.questlog_web.models import WebCommunityPost, WebLFGGroup, WebPost


ROOT = Path(__file__).resolve().parents[1]


class RecordingSession:
    def __init__(self):
        self.added = []

    def add(self, value):
        self.added.append(value)


class LFGGroupPostTests(SimpleTestCase):
    def setUp(self):
        self.db = RecordingSession()
        self.actor = SimpleNamespace(id=7)
        self.group = SimpleNamespace(
            id=44,
            creator_id=7,
            share_token='Ab12Cd34',
            title='Friday Night Raid',
            description='Learning run. New players welcome.',
            game_name='Final Fantasy XIV Online',
            game_image_url='https://images.igdb.com/igdb/image/upload/t_cover_big/test.jpg',
            status='open',
            scheduled_time=1_800_000_000,
            duration_hours=2,
            timezone='America/New_York',
            current_size=1,
            group_size=8,
            use_roles=True,
            tanks_needed=2,
            healers_needed=2,
            dps_needed=4,
            support_needed=0,
            voice_platform='discord',
            created_at=1_700_000_000,
        )
        self.snapshot = {
            'schema': {
                'group_fields': [
                    {'key': 'activity', 'label': 'Activity'},
                    {'key': 'difficulty', 'label': 'Difficulty'},
                ],
                'member_fields': [
                    {'key': 'job', 'label': 'Job'},
                ],
            },
            'group_values': {
                'activity': 'Raid',
                'difficulty': 'Savage',
                '_questlog_play_together': {
                    'gaming_platform': 'pc',
                    'communication_preference': 'voice_required',
                    'voice_service': 'Discord',
                },
            },
        }

    def test_payload_keeps_every_visible_group_and_member_tag(self):
        payload = build_group_post_payload(
            self.db,
            self.group,
            snapshot=self.snapshot,
            member_selections={'job': 'Paladin'},
        )

        self.assertEqual(payload['gaming_platform'], 'PC')
        self.assertEqual(payload['communication'], 'Voice required')
        self.assertEqual(payload['openings'], 7)
        self.assertEqual(payload['tags'], [
            {'label': 'Activity', 'value': 'Raid'},
            {'label': 'Difficulty', 'value': 'Savage'},
            {'label': 'Job', 'value': 'Paladin'},
        ])
        self.assertEqual(
            payload['role_needs'],
            [
                {'label': 'Tank', 'count': 2},
                {'label': 'Healer', 'count': 2},
                {'label': 'DPS', 'count': 4},
            ],
        )

    def test_play_together_group_creates_one_standard_feed_post(self):
        post = publish_group_creation_post(
            self.db,
            self.actor,
            self.group,
            snapshot=self.snapshot,
            member_selections={'job': 'Paladin'},
        )

        self.assertIsInstance(post, WebPost)
        self.assertEqual(self.db.added, [post])
        self.assertEqual(post.post_type, 'lfg_group')
        self.assertEqual(post.lfg_group_id, self.group.id)
        self.assertEqual(post.game_tag_name, self.group.game_name)
        self.assertIn('"type":"lfg_group"', post.link_preview)
        self.assertIn('Activity: Raid', post.content)

    def test_community_group_creates_one_linked_wall_post_instead(self):
        community = SimpleNamespace(id=13, name='Casual Heroes')
        post = publish_group_creation_post(
            self.db,
            self.actor,
            self.group,
            snapshot=self.snapshot,
            member_selections={'job': 'Paladin'},
            community=community,
        )

        self.assertIsInstance(post, WebCommunityPost)
        self.assertNotIsInstance(post, WebPost)
        self.assertEqual(self.db.added, [post])
        self.assertEqual(post.community_id, 13)
        self.assertEqual(post.lfg_group_id, 44)
        self.assertIn('Open group: https://questlog.casual-heroes.com/lfg/Ab12Cd34/', post.content)

    def test_site_create_path_enables_activity_publication(self):
        source = (
            ROOT / 'app/questlog_web/views_discovery.py'
        ).read_text(encoding='utf-8')
        self.assertIn('publish_activity=True', source)

    def test_feed_and_wall_render_structured_group_cards(self):
        post_card = (
            ROOT / 'app/questlog_web/templates/questlog_web/partials/post_card.html'
        ).read_text(encoding='utf-8')
        community = (
            ROOT / 'app/questlog_web/templates/questlog_web/community_detail.html'
        ).read_text(encoding='utf-8')

        self.assertIn('renderQuestLogLfgGroupCard', post_card)
        self.assertIn("post.post_type === 'lfg_group'", post_card)
        self.assertIn('.ql-feed-lfg-art { align-self:start;height:6.75rem;width:4.75rem }', post_card)
        self.assertIn('class="ql-game-art-cover"', post_card)
        self.assertNotIn('ql-game-art flex min-h-36', post_card)
        self.assertIn('{% include "questlog_web/partials/post_card.html" %}', community)
        self.assertIn('renderQuestLogLfgGroupCard(p.lfg_group)', community)
        self.assertNotIn('function buildWallLfgCard', community)
        self.assertIn('p.lfg_group', community)

    def test_player_descriptions_remain_complete_on_every_lfg_card_surface(self):
        base = (
            ROOT / 'app/questlog_web/templates/questlog_web/base_web.html'
        ).read_text(encoding='utf-8')
        post_card = (
            ROOT / 'app/questlog_web/templates/questlog_web/partials/post_card.html'
        ).read_text(encoding='utf-8')
        browse = (
            ROOT / 'app/questlog_web/templates/questlog_web/lfg_browse.html'
        ).read_text(encoding='utf-8')
        activity = (
            ROOT / 'app/questlog_web/templates/questlog_web/lfg_my_groups.html'
        ).read_text(encoding='utf-8')
        detail = (
            ROOT / 'app/questlog_web/templates/questlog_web/lfg_detail.html'
        ).read_text(encoding='utf-8')
        self.assertIn('.ql-player-description {', base)
        self.assertIn('white-space: pre-wrap;', base)
        self.assertIn('overflow-wrap: anywhere;', base)
        for surface in (post_card, browse, activity, detail):
            self.assertIn('ql-player-description', surface)
        self.assertNotIn('line-clamp-2 text-xs leading-5 text-neutral-300', post_card)
        self.assertNotIn('line-clamp-2 text-xs leading-5 text-neutral-300', browse)
        self.assertNotIn('repeat(3, minmax(0, 1fr))', browse)

    def test_all_list_surfaces_use_the_canonical_payload_map(self):
        social = (ROOT / 'app/questlog_web/views_social.py').read_text(encoding='utf-8')
        discovery = (ROOT / 'app/questlog_web/views_discovery.py').read_text(encoding='utf-8')
        browse = (
            ROOT / 'app/questlog_web/templates/questlog_web/lfg_browse.html'
        ).read_text(encoding='utf-8')
        self.assertGreaterEqual(social.count('build_group_post_payload_map('), 2)
        self.assertGreaterEqual(discovery.count('build_group_post_payload_map('), 2)
        self.assertGreaterEqual(discovery.count("'card': card_map[group.id]"), 2)
        self.assertIn('const card = group.card;', browse)
        self.assertIn('(card.tags || []).map', browse)
        self.assertIn('(card.role_needs || []).map', browse)
        self.assertIn('renderCanonicalGroupAttributes(group)', browse)

    def test_feed_promotion_expires_without_closing_the_group(self):
        self.group.feed_published_at = 1_700_000_000
        self.assertEqual(lfg_feed_expires_at(self.group), 1_700_604_800)
        self.assertTrue(lfg_feed_is_active(self.group, now=1_700_604_799))
        self.assertFalse(lfg_feed_is_active(self.group, now=1_700_604_800))
        self.assertEqual(self.group.status, 'open')

    def test_feed_promotion_timestamp_belongs_to_the_canonical_group_model(self):
        self.assertIn('feed_published_at', WebLFGGroup.__table__.columns)

    def test_cancelled_and_completed_groups_never_remain_feed_active(self):
        self.group.feed_published_at = 1_700_000_000
        for status in ('completed', 'cancelled', 'closed'):
            self.group.status = status
            self.assertFalse(lfg_feed_is_active(self.group, now=1_700_000_001))

    def test_repost_controls_exist_on_both_owner_surfaces(self):
        post_card = (
            ROOT / 'app/questlog_web/templates/questlog_web/partials/post_card.html'
        ).read_text(encoding='utf-8')
        browse = (
            ROOT / 'app/questlog_web/templates/questlog_web/lfg_browse.html'
        ).read_text(encoding='utf-8')
        urls = (ROOT / 'app/questlog_web/urls.py').read_text(encoding='utf-8')
        self.assertIn('data-questlog-lfg-repost', post_card)
        self.assertIn('data-lfg-action="repost-feed"', browse)
        self.assertIn("repost-feed/", urls)

    def test_repost_restarts_window_and_refreshes_existing_activity(self):
        self.group.feed_published_at = 1_700_000_000
        db = MagicMock()
        with patch(
            'app.questlog_web.lfg_service.get_group', return_value=self.group,
        ), patch(
            'app.questlog_web.lfg_service.build_group_post_payload',
            return_value={'type': 'lfg_group', 'group_id': self.group.id},
        ):
            result = repost_group_to_feed(
                db, SimpleNamespace(id=7, is_admin=False, is_mod=False),
                self.group.id, now=1_800_000_000,
            )

        self.assertIs(result, self.group)
        self.assertEqual(self.group.feed_published_at, 1_800_000_000)
        self.assertEqual(db.query.return_value.filter.return_value.update.call_count, 2)
