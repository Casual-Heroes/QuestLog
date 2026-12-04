import io
import json
import os
import time
from contextlib import contextmanager
from inspect import unwrap
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from django.core.management import call_command
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import Http404
from django.urls import resolve, reverse
from django.test import RequestFactory, SimpleTestCase
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.admin_operations import views_admin
from app.admin_operations.views_admin import _community_review_groups
from app.communities_social.gamer_hubs import (
    GamerHub, GamerHubSlug, community_discovery_games, community_game_match, for_parent, hub_cards, hub_url_for, igdb_choice,
)
from app.utils.igdb import IGDBGame
from app.communities_social import views_gamer_hubs
from app.communities_social.views_gamer_hubs import _create, _game_choices, _invite, parent_hub_context
from app.discovery_library import views_discovery
from app.questlog_web.navigation import build_primary_navigation
from app.questlog_web.models import PlatformType, WebCommunity, WebCommunityBotConfig, WebCommunityEvent, WebCommunityMember, WebUser


class GamerHubTests(SimpleTestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        self.addCleanup(self.engine.dispose)
        GamerHub.metadata.create_all(self.engine, tables=[
            WebUser.__table__, WebCommunity.__table__, WebCommunityMember.__table__,
            GamerHub.__table__, GamerHubSlug.__table__, WebCommunityEvent.__table__, WebCommunityBotConfig.__table__,
        ])
        self.games = {'ffxiv': 'Final Fantasy XIV'}
        self.factory = RequestFactory()
        with self.db() as db:
            db.add(WebCommunity(id=40, name='Parent', owner_id=1, platform=PlatformType.FLUXER,
                                platform_id='parent-space', community_group_id=40, created_at=1, updated_at=1,
                                is_active=True, is_banned=False, site_xp_to_guild=True))
            db.add(WebCommunityMember(user_id=2, community_id=40, role='member', joined_at=1))

    @contextmanager
    def db(self):
        with Session(self.engine) as db:
            yield db
            db.commit()

    def create_hub(self, parent=''):
        with self.db() as db:
            return _create(db, 1, {'name': 'Casual raid', 'game': 'ffxiv', 'parent': parent}, self.games)

    def test_independent_hub_starts_unlisted_and_uses_existing_membership(self):
        hub_id = self.create_hub()
        with self.db() as db:
            row = db.get(WebCommunity, hub_id)
            self.assertFalse(row.allow_discovery)
            self.assertIsNone(row.platform_id)
            self.assertIsNone(db.get(GamerHub, hub_id).parent_id)
            self.assertEqual(hub_cards(db), [])
            self.assertEqual(hub_cards(db, user_id=1, include_public=False)[0]['id'], hub_id)
            self.assertEqual(db.query(WebCommunityMember).filter_by(community_id=hub_id).one().role, 'owner')
            row.network_status = 'pending'
            self.assertEqual(hub_cards(db), [])
            row.network_status, row.allow_discovery = 'approved', True
            db.flush()
            self.assertEqual(hub_cards(db, game='ffxiv', name='raid')[0]['id'], hub_id)
            self.assertEqual(hub_cards(db, name='%'), [])

    def test_parent_membership_and_platform_links_are_separate(self):
        hub_id = self.create_hub('40')
        with self.db() as db:
            parent = db.get(WebCommunity, 40)
            hub = db.get(WebCommunity, hub_id)
            self.assertIsNone(hub.community_group_id)
            self.assertFalse(hub.site_xp_to_guild)
            self.assertEqual(for_parent(db, parent, viewer_id=2), [])
            self.assertEqual(for_parent(db, parent, viewer_id=1)[0]['id'], hub_id)
            with self.assertRaises(Http404):
                _create(db, 2, {'name': 'Other', 'game': 'ffxiv', 'parent': '40'}, self.games)

    def test_hub_owner_lists_without_approval_and_moderator_can_hide(self):
        hub_id = self.create_hub()
        owner = self.factory.post('/submit-discovery/')
        owner.web_user = SimpleNamespace(id=1)
        outsider = self.factory.post('/submit-discovery/')
        outsider.web_user = SimpleNamespace(id=2)

        def moderate(action, identity=hub_id):
            request = self.factory.post('/moderate/', json.dumps({'action': action}),
                                        content_type='application/json')
            request.web_user = SimpleNamespace(id=5, is_admin=True)
            return unwrap(views_admin.api_admin_community_action)(request, identity)

        with (patch.object(views_gamer_hubs, 'get_db_session', self.db),
              patch.object(views_admin, 'get_db_session', self.db),
              patch.object(views_admin, 'log_admin_action')):
            with self.assertRaises(Http404):
                unwrap(views_gamer_hubs.submit_discovery)(outsider, hub_id)
            self.assertEqual(unwrap(views_gamer_hubs.submit_discovery)(owner, hub_id).status_code, 302)
            self.assertEqual(moderate('approve').status_code, 400)
            with self.db() as db:
                self.assertEqual([hub['id'] for hub in hub_cards(db)], [hub_id])
            self.assertEqual(moderate('toggle_discovery').status_code, 200)
            self.assertEqual(unwrap(views_gamer_hubs.submit_discovery)(owner, hub_id).status_code, 403)
            with self.db() as db:
                self.assertEqual(hub_cards(db), [])
            self.assertEqual(moderate('toggle_discovery').status_code, 200)
            self.assertEqual(moderate('approve', 40).status_code, 200)
            with self.db() as db:
                self.assertEqual([hub['id'] for hub in hub_cards(db)], [hub_id])
                self.assertEqual(db.get(WebCommunity, 40).network_status, 'approved')

    def test_verified_members_join_and_leave_through_the_existing_api(self):
        hub_id = self.create_hub('40')
        view = views_discovery.api_community_membership
        while hasattr(view, '__wrapped__'):
            view = view.__wrapped__

        def action(community_id, command, verified):
            request = self.factory.post('/membership/', json.dumps({'action': command}),
                                        content_type='application/json')
            request.web_user = SimpleNamespace(id=2, email_verified=verified)
            return view(request, community_id).status_code

        with patch.object(views_discovery, 'get_db_session', self.db):
            self.assertEqual(action(hub_id, 'join', False), 403)
            self.assertEqual(action(hub_id, 'join', True), 200)
            self.assertEqual(action(hub_id, 'join', True), 200)
            self.assertEqual(action(40, 'join', True), 403)
            with self.db() as db:
                self.assertEqual(hub_cards(db, user_id=2, include_public=False)[0]['id'], hub_id)
            self.assertEqual(action(hub_id, 'leave', True), 200)
            with self.db() as db:
                self.assertEqual(hub_cards(db, user_id=2, include_public=False), [])
                self.assertIsNotNone(db.query(WebCommunityMember).filter_by(user_id=2, community_id=40).first())

    def test_game_catalog_and_invite_validation(self):
        self.assertEqual(_game_choices()['ffxiv'], 'Final Fantasy XIV')
        self.assertEqual(_invite('https://stt.gg/invite-example'), 'https://stt.gg/invite-example')
        for value in ('http://discord.gg/example', 'https://discord.gg.example.org/test',
                      'https://person@discord.gg/example', 'https://root.gg:444/example'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                _invite(value)

    def test_global_community_navigation_includes_gamer_hubs(self):
        community = next(item for item in build_primary_navigation(None)['primary']
                         if item['key'] == 'community')
        children = [item['key'] for item in community['children']]
        index = children.index('communities')
        self.assertEqual(children[index + 1], 'gamer_hubs')
        self.assertEqual(community['children'][index + 1]['label'], 'Player Hubs')
        self.assertEqual(community['children'][index + 1]['href'], reverse('gamer_hubs'))
        self.assertIn('gamer_hubs', community['active_pages'])

    def test_create_and_submit_use_the_same_hub(self):
        user = SimpleNamespace(id=1, email_verified=True, username='hub-owner')
        create_path = reverse('gamer_hub_create')
        extra = igdb_choice(IGDBGame({'id': 99999, 'name': 'Fixture Adventure'}))['selection']
        profile = {'name': 'Local FC', 'game': 'ffxiv', 'parent': '40', 'description': 'Weekend dungeon runs.',
                   'invite_url': 'https://fluxer.gg/example', 'website_url': 'https://example.com',
                   'twitch_url': 'https://twitch.tv/example', 'youtube_url': 'https://youtube.com/@fixture',
                   'twitter_url': 'https://x.com/example', 'guild_game': ['ffxiv'], 'guild_game_name': 'Local Company',
                   'additional_game': [extra], 'tags': ['Casual', 'PvE'], 'member_count': '12', 'allow_joins': 'no'}
        request = self.factory.post(create_path, {
            **profile, 'icon': SimpleUploadedFile('icon.png', b'fixture', 'image/png'),
        })
        with patch.object(views_gamer_hubs, 'get_db_session', self.db), patch(
            'app.questlog_web.helpers.get_web_user', return_value=user,
        ), patch('app.questlog_web.helpers.cache.get', return_value=None), patch(
            'app.questlog_web.helpers._apply_cached_web_user_navigation', return_value=True,
        ), patch.object(views_gamer_hubs, 'is_ratelimited', return_value=False), patch.object(
            views_gamer_hubs, 'process_uploaded_image', return_value={'image_url': '/media/fixture-icon.webp'},
        ):
            request.session = {'hp_visit_last': views_gamer_hubs.datetime.now(
                views_gamer_hubs.timezone.utc
            ).strftime('%Y-%m-%d')}
            response = resolve(create_path).func(request)
            self.assertEqual(response.status_code, 302)
            standalone = self.factory.post(create_path, {'name': 'Independent hub', 'game': 'ffxiv'})
            standalone.session = request.session.copy()
            standalone_response = resolve(create_path).func(standalone)
            self.assertEqual(standalone_response.status_code, 302)
            self.assertEqual(response.url, '/gamer-hubs/local-fc/')
            self.assertEqual(standalone_response.url, '/gamer-hubs/independent-hub/')
            invalid = self.factory.post(create_path, {**profile, 'name': 'Invalid profile', 'website_url': 'https://'})
            invalid.session = request.session.copy()
            rejected = resolve(create_path).func(invalid)
            self.assertContains(rejected, 'Enter a valid HTTPS link for Website.', status_code=400)
            self.assertContains(rejected, 'Weekend dungeon runs.', status_code=400)
            self.assertContains(rejected, 'Fixture Adventure', status_code=400)
            with self.db() as db:
                hub_id = db.query(GamerHubSlug).filter_by(slug='local-fc').one().community_id
                standalone_id = db.query(GamerHubSlug).filter_by(slug='independent-hub').one().community_id
            submit_path = reverse('gamer_hub_submit_discovery', args=[hub_id])
            self.assertEqual(resolve(submit_path).func(self.factory.post(submit_path), hub_id).url, response.url)
        with self.db() as db:
            hub = db.get(GamerHub, hub_id)
            self.assertEqual(hub.parent_id, 40)
            self.assertIsNone(db.get(GamerHub, standalone_id).parent_id)
            self.assertEqual(db.get(WebCommunity, hub_id).network_status, 'none')
            self.assertTrue(db.get(WebCommunity, hub_id).allow_discovery)
            saved = db.get(WebCommunity, hub_id)
            for field in ('description', 'website_url', 'twitch_url', 'youtube_url', 'twitter_url',
                          'invite_url', 'guild_game_name'):
                self.assertEqual(getattr(saved, field), profile[field])
            self.assertEqual(saved.icon_url, '/media/fixture-icon.webp')
            self.assertEqual(saved.member_count, 12)
            self.assertFalse(saved.allow_joins)
            self.assertEqual(json.loads(saved.tags), ['Casual', 'PvE'])
            self.assertEqual(json.loads(saved.guild_game), ['ffxiv'])
            self.assertEqual(json.loads(saved.games), ['Final Fantasy XIV', 'Fixture Adventure'])
            self.assertIsNone(db.query(WebCommunity).filter_by(name='Invalid profile').first())
            self.assertEqual([card['id'] for card in hub_cards(db)], [hub_id])

    def test_parent_features_events_only_from_published_hubs(self):
        visible_id = self.create_hub('40')
        unlisted_id = self.create_hub('40')
        now = int(time.time())
        with self.db() as db:
            public = db.get(WebCommunity, visible_id)
            public.network_status, public.allow_discovery = 'approved', True
            for hub_id in [visible_id, unlisted_id]:
                db.add(WebCommunityEvent(community_id=hub_id, created_by=1, title='Raid',
                                         starts_at=now + 100, created_at=now, updated_at=now))
            context = parent_hub_context(db, db.get(WebCommunity, 40), SimpleNamespace(id=1))
            self.assertEqual({hub['id'] for hub in context['gamer_hubs']}, {visible_id, unlisted_id})
            self.assertEqual([event['hub_id'] for event in context['gamer_hub_events']], [visible_id])

    def test_schema_activation_is_additive_and_idempotent(self):
        GamerHubSlug.__table__.drop(self.engine)
        GamerHub.__table__.drop(self.engine)
        output = io.StringIO()
        with patch('app.communities_social.management.commands.ensure_gamer_hubs.get_db_session', self.db):
            call_command('ensure_gamer_hubs', preflight=True, stdout=output)
            self.assertIn('creation is pending', output.getvalue())
            call_command('ensure_gamer_hubs', stdout=output)
            call_command('ensure_gamer_hubs', stdout=output)
            call_command('ensure_gamer_hubs', check=True, stdout=output)
        with self.db() as db:
            self.assertEqual(db.get(WebCommunity, 40).name, 'Parent')
            self.assertIsNotNone(db.query(WebCommunityMember).filter_by(community_id=40).first())

    def test_moderation_keeps_same_named_parent_and_hub_separate(self):
        hub_id = self.create_hub('40')
        with self.db() as db:
            parent = db.get(WebCommunity, 40)
            hub = db.get(WebCommunity, hub_id)
            hub.name = parent.name
            groups = _community_review_groups(db, [parent, hub])
            self.assertEqual([[row.id for row in group] for group in groups], [[40], [hub_id]])

    def test_igdb_search_creates_hub_for_game_outside_questlog_catalog(self):
        search = views_discovery.api_igdb_search
        while hasattr(search, '__wrapped__'):
            search = search.__wrapped__
        game = IGDBGame({'id': 99999, 'name': 'Fixture Adventure',
                         'cover': {'image_id': 'cofixture'}, 'screenshots': [{'image_id': 'scfixture'}]})
        request = self.factory.get('/api/igdb/search/', {'q': 'Fixture Adventure', 'purpose': 'gamer-hub'})
        with patch.dict(os.environ, {'IGDB_CLIENT_ID': 'fixture', 'IGDB_CLIENT_SECRET': 'fixture'}), patch(
            'app.utils.igdb.search_games', new=AsyncMock(return_value=[game]),
        ):
            data = json.loads(search(request).content)['games'][0]
        values = {'name': 'Adventure players', 'igdb_game': data['selection']}
        with self.db() as db:
            hub_id = _create(db, 1, values, self.games)
            row = db.get(WebCommunity, hub_id)
            row.network_status, row.allow_discovery = 'approved', True
            self.assertEqual(hub_cards(db, game='igdb:99999')[0]['game_name'], 'Fixture Adventure')
            self.assertEqual(row.icon_url, '/api/game-artwork/igdb/t_cover_big/cofixture.jpg')
            self.assertEqual(row.banner_url, '/api/game-artwork/igdb/t_screenshot_big/scfixture.jpg')
            values['igdb_game'] += 'tampered'
            with self.assertRaises(ValueError):
                _create(db, 1, values, self.games)

    def test_create_accepts_twenty_games_including_the_main_game(self):
        extras = [igdb_choice(IGDBGame({'id': 20000 + index, 'name': f'Game {index}'}))['selection']
                  for index in range(20)]
        with self.db() as db:
            values = {'name': 'Multigame hub', 'game': 'ffxiv'}
            hub_id = _create(db, 1, values, self.games, choices={'additional_game': extras[:19]})
            self.assertEqual(json.loads(db.get(WebCommunity, hub_id).games),
                             ['Final Fantasy XIV', *[f'Game {index}' for index in range(19)]])
            with self.assertRaisesRegex(ValueError, 'up to 20 games'):
                _create(db, 1, values, self.games, choices={'additional_game': extras})

    def test_hosted_fluxer_event_webhook_save_test_and_delivery(self):
        endpoint = views_discovery.api_community_integrations
        while hasattr(endpoint, '__wrapped__'):
            endpoint = endpoint.__wrapped__
        url = 'https://fluxer.com/api/webhooks/123456/fixture-token'
        lfg_url = 'https://fluxer.com/api/v1/webhooks/654321/fixture-lfg-token'

        def submit(body, user_id=1):
            request = self.factory.post('/integrations/', json.dumps(body), content_type='application/json')
            request.web_user = SimpleNamespace(id=user_id)
            return endpoint(request, 40)

        with patch.object(views_discovery, 'get_db_session', self.db), patch(
            'requests.post', return_value=SimpleNamespace(status_code=204),
        ) as send:
            values = {'event_fluxer_webhook_url': url, 'lfg_fluxer_webhook_url': lfg_url}
            self.assertEqual(submit(values, user_id=2).status_code, 403)
            saved = submit(values)
            self.assertEqual(saved.status_code, 200)
            self.assertNotIn(b'fixture-token', saved.content)
            send.assert_not_called()
            self.assertEqual(submit({'action': 'test', 'platform': 'fluxer', 'url': url}).status_code, 200)
            with self.db() as db:
                row = db.get(WebCommunity, 40)
                self.assertTrue(row.fluxer_webhook_url.startswith('fernet:'))
                lfg = db.query(WebCommunityBotConfig).filter_by(platform='fluxer').one()
                self.assertEqual(views_discovery.read_webhook_secret(lfg.webhook_url), lfg_url)
                event = SimpleNamespace(id=1, starts_at=1, title='Fixture', duration_mins=60,
                                        game_tag_name='', description='', game_cover_url='')
                self.assertEqual(views_discovery._fire_event_webhook(db, row, event), 1)
            self.assertEqual([call.args[0] for call in send.call_args_list], [url, url])
            self.assertTrue(all(call.kwargs['allow_redirects'] is False for call in send.call_args_list))

    def test_gamer_hub_urls_survive_renames_and_name_collisions(self):
        with self.db() as db:
            first = _create(db, 1, {'name': 'Elden Heroes', 'game': 'ffxiv'}, self.games)
            other = _create(db, 1, {'name': 'Elden Heroes', 'game': 'ffxiv'}, self.games)
            reserved = _create(db, 1, {'name': 'Create', 'game': 'ffxiv'}, self.games)
            number = _create(db, 1, {'name': '123', 'game': 'ffxiv'}, self.games)
            db.get(WebCommunity, first).name = 'Renamed group'
            self.assertEqual(hub_url_for(db, first), '/gamer-hubs/elden-heroes/')
            self.assertEqual(hub_url_for(db, other), f'/gamer-hubs/elden-heroes-{other}/')
            self.assertEqual(hub_url_for(db, reserved), f'/gamer-hubs/create-{reserved}/')
            self.assertEqual(hub_url_for(db, number), f'/gamer-hubs/123-{number}/')
        with patch.object(views_gamer_hubs, 'get_db_session', self.db), patch(
            'app.questlog_web.helpers.get_web_user', return_value=None,
        ), patch.object(views_gamer_hubs, 'render') as render:
            request = self.factory.get(f'/gamer-hubs/{first}/?from=bookmark')
            self.assertEqual(views_gamer_hubs.detail(request, hub_id=first).status_code, 301)
            self.assertEqual(views_gamer_hubs.detail(request, hub_id=first).url,
                             '/gamer-hubs/elden-heroes/?from=bookmark')
            views_gamer_hubs.detail(request, slug='elden-heroes')
            self.assertEqual(render.call_args.args[2]['hub_name'], 'Renamed group')
            self.assertEqual(render.call_args.args[2]['community_id'], first)
            with self.db() as db:
                db.get(WebCommunity, first).is_banned = True
            with self.assertRaises(Http404):
                views_gamer_hubs.detail(request, slug='elden-heroes')

    def test_backfill_assigns_missing_slug_and_keeps_existing_slug(self):
        hub_id = self.create_hub()
        with self.db() as db:
            db.delete(db.get(GamerHubSlug, hub_id))
        with patch('app.communities_social.management.commands.ensure_gamer_hubs.get_db_session', self.db):
            call_command('ensure_gamer_hubs', stdout=io.StringIO())
            with self.db() as db:
                self.assertEqual(hub_url_for(db, hub_id), '/gamer-hubs/casual-raid/')
                db.get(WebCommunity, hub_id).name = 'New name'
            call_command('ensure_gamer_hubs', stdout=io.StringIO())
        with self.db() as db:
            self.assertEqual(hub_url_for(db, hub_id), '/gamer-hubs/casual-raid/')

    def test_profile_persists_additional_games_and_preserves_main_game(self):
        hub_id = self.create_hub()
        view = views_discovery.api_community_detail
        while hasattr(view, '__wrapped__'):
            view = view.__wrapped__

        def save(games, *, community_id=hub_id, owner=1):
            request = self.factory.put(
                '/community/', json.dumps({'name': 'Casual raid', 'games': games}),
                content_type='application/json',
            )
            request.web_user = SimpleNamespace(id=owner)
            return view(request, community_id)

        def reload_games():
            request = self.factory.get('/community/')
            request.web_user = SimpleNamespace(id=1)
            body = json.loads(view(request, hub_id).content)
            return body['main_game'], [game['name'] for game in body['games']]

        with patch.object(views_discovery, 'get_db_session', self.db), patch(
            'app.questlog_web.legacy_history.record_legacy_history',
        ), patch.object(views_discovery, '_enrich_community_games', side_effect=(
            lambda _db, names: [{'name': name} for name in names]
        )):
            self.assertEqual(save(['Palworld'], owner=2).status_code, 403)
            self.assertEqual(save('Palworld').status_code, 400)
            self.assertEqual(save(['Palworld', ' palworld ', 'final fantasy xiv']).status_code, 200)
            self.assertEqual(reload_games(), ('Final Fantasy XIV', ['Final Fantasy XIV', 'Palworld']))
            with self.db() as db:
                hub = db.get(GamerHub, hub_id)
                row = db.get(WebCommunity, hub_id)
                self.assertEqual(hub.game, 'ffxiv')
                self.assertEqual(community_discovery_games(db, row), ['Final Fantasy XIV'])
                self.assertIsNone(db.query(WebCommunity).filter(
                    WebCommunity.id == hub_id, community_game_match(db, 'palworld'),
                ).first())
            self.assertEqual(save([f'Game {index}' for index in range(22)]).status_code, 200)
            self.assertEqual(len(reload_games()[1]), 20)
            self.assertEqual(save([]).status_code, 200)
            self.assertEqual(reload_games(), ('Final Fantasy XIV', ['Final Fantasy XIV']))
            self.assertEqual(save(['Palworld', 'Elden Ring'], community_id=40).status_code, 200)
            with self.db() as db:
                self.assertEqual(community_discovery_games(db, db.get(WebCommunity, 40)),
                                 ['Palworld', 'Elden Ring'])
                native_game = db.get(GamerHub, hub_id)
                native_game.game = 'igdb:9999'
                db.get(WebCommunity, hub_id).games = json.dumps(['Palworld', 'Enshrouded'])
                self.assertIsNotNone(db.query(WebCommunity).filter(
                    WebCommunity.id == hub_id, community_game_match(db, 'palworld'),
                ).first())
                self.assertIsNone(db.query(WebCommunity).filter(
                    WebCommunity.id == hub_id, community_game_match(db, 'enshrouded'),
                ).first())
