import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase, override_settings
from django.http import Http404, HttpResponse
from django.urls import resolve, reverse
from sqlalchemy import create_engine, text

from app.questlog_web.models import WebCommunity, WebUser
from app.questlog_web.helpers import _sidebar_primary_community, community_creation_access
from app.questlog_web.views_discovery import (
    _discord_invite_code,
    _resolve_discord_invite,
    api_communities,
    api_community_detail,
)
from app.discovery_library.views_discovery import _community_fc_page


class CommunityRegressionTests(SimpleTestCase):
    def test_settings_route_is_owner_scoped_and_not_cacheable(self):
        from app.communities_social import views_pages

        path = reverse('questlog_web_community_settings', args=[12])
        self.assertIs(resolve(path).func, views_pages.community_settings)
        request = RequestFactory().get(path)
        request.web_user = SimpleNamespace(id=34)
        query = MagicMock()
        with patch.object(views_pages, 'get_db_session') as session, \
                patch.object(views_pages, 'render', return_value=HttpResponse()) as render:
            session.return_value.__enter__.return_value.query.return_value.filter_by.return_value = query
            view = views_pages.community_settings.__wrapped__.__wrapped__
            query.first.return_value = None
            with self.assertRaises(Http404):
                view(request, 12)
            render.assert_not_called()
            query.first.return_value = SimpleNamespace(id=12, name='Example')
            response = view(request, 12)
            session.return_value.__enter__.return_value.query.return_value.filter_by.assert_called_with(
                id=12, owner_id=34, is_active=True, is_banned=False,
            )
            self.assertEqual(response.headers['Cache-Control'], 'private, no-store')
            self.assertEqual(render.call_args.args[2]['community_settings_id'], 12)

    def test_existing_ffxiv_fc_affiliation_follows_platform_group(self):
        original = SimpleNamespace(id=7, community_group_id=7)
        linked_platform = SimpleNamespace(id=8, community_group_id=7)
        unrelated = SimpleNamespace(id=17, community_group_id=17, name='Casual Heroes')
        self.assertEqual(_community_fc_page(original, ['ffxiv']), '/ffxiv/tools/fc/')
        self.assertEqual(_community_fc_page(linked_platform, ['ffxiv']), '/ffxiv/tools/fc/')
        self.assertIsNone(_community_fc_page(unrelated, ['ffxiv']))
        self.assertIsNone(_community_fc_page(original, ['wow']))

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        social_root = Path(__file__).resolve().parents[1]
        root = social_root.parent
        app_root = root / 'questlog_web'
        lfg_root = root / 'lfg'
        cls.views = (
            root / 'discovery_library' / 'views_discovery.py'
        ).read_text(encoding='utf-8')
        cls.models = (app_root / 'models.py').read_text(encoding='utf-8')
        cls.community_template = (
            social_root / 'templates' / 'questlog_web' / 'community_detail.html'
        ).read_text(encoding='utf-8')
        cls.communities_template = (
            social_root / 'templates' / 'questlog_web' / 'communities.html'
        ).read_text(encoding='utf-8')
        cls.lfg_template = (
            lfg_root / 'templates' / 'questlog_web' / 'lfg_create.html'
        ).read_text(encoding='utf-8')
        cls.lfg_browse_template = (
            lfg_root / 'templates' / 'questlog_web' / 'lfg_browse.html'
        ).read_text(encoding='utf-8')
        cls.legacy_template = (
            app_root / 'templates' / 'questlog_web' / 'legacy.html'
        ).read_text(encoding='utf-8')
        cls.schema_command = (
            social_root / 'management' / 'commands' / 'ensure_community_wall_media.py'
        ).read_text(encoding='utf-8')

    def test_direct_lfg_prefill_has_catalog_and_steam_artwork_fallbacks(self):
        self.assertIn('resolvePrefilledGame(name)', self.lfg_template)
        self.assertIn('/api/igdb/search/?q=', self.lfg_template)
        self.assertIn('/api/steam/game-search/?q=', self.lfg_template)
        self.assertIn('/api/library/cover-fallback/?name=', self.lfg_template)

    def test_direct_lfg_prefill_does_not_run_orphaned_choice_builder(self):
        start = self.lfg_template.index('function updateGameSpecificOptions(gameName)')
        end = self.lfg_template.index('function renderFFXIVJobPicker(wrapper, field)', start)
        update_function = self.lfg_template[start:end]

        self.assertNotIn('if (!choices.length)', update_function)
        self.assertNotIn('conditionalSelects[field.name] = inst', update_function)

    def test_external_lfg_filter_resolves_artwork_for_any_game(self):
        self.assertIn('resolveExternalGameFilter(initialGameFilter)', self.lfg_browse_template)
        self.assertIn('/api/igdb/search/?q=', self.lfg_browse_template)
        self.assertIn('/api/steam/game-search/?q=', self.lfg_browse_template)
        self.assertIn('/api/library/cover-fallback/?name=', self.lfg_browse_template)
        self.assertIn('normalizedGameName(game.name) === normalized', self.lfg_browse_template)

    def test_wall_reads_all_platform_rows_without_moving_old_posts(self):
        self.assertIn('community_ids = _community_group_ids(db, community)', self.views)
        self.assertIn('WebCommunityPost.community_id.in_(community_ids)', self.views)
        self.assertIn('primary_community = _community_primary_row(db, community)', self.views)

    def test_members_are_recovered_from_both_connected_platforms(self):
        self.assertIn('JOIN guild_members gm', self.views)
        self.assertIn('JOIN web_fluxer_members fm', self.views)
        self.assertIn("'total': total", self.views)
        self.assertIn('questlogMemberCount', self.community_template)

    def test_community_tabs_have_one_loader_and_one_result_target_each(self):
        for element_id in (
            'lfgLoading',
            'lfgList',
            'lfgEmpty',
            'membersLoading',
            'memberGrid',
            'networkLoading',
            'networkFeed',
        ):
            self.assertEqual(
                self.community_template.count(f'id="{element_id}"'),
                1,
                f'duplicate DOM id: {element_id}',
            )

    def test_community_lfg_tab_uses_the_canonical_card_renderer(self):
        start = self.community_template.index('window.loadLFG = async function()')
        end = self.community_template.index('// ---- Members ----', start)
        lfg_tab_loader = self.community_template[start:end]
        self.assertIn('renderQuestLogLfgGroupCard(g.card || {', lfg_tab_loader)
        self.assertNotIn("(g.max_size || '?')", lfg_tab_loader)
        self.assertIn("'card': card_map[group.id]", self.views)
        self.assertIn('lfg_group_map = build_group_post_payload_map(', self.views)

    def test_community_lfg_creation_keeps_its_wall_origin(self):
        self.assertIn("{% url 'questlog_web_lfg_create' %}?community_id={{ community_id }}", self.community_template)
        self.assertEqual(self.community_template.count('data-community-lfg-create'), 3)
        self.assertIn("control.classList.toggle('hidden', d.can_create_group !== true)", self.community_template)
        self.assertIn('Groups created here live on this community', self.community_template)
        self.assertIn('const lockedCommunityId =', self.lfg_template)
        self.assertIn(
            "community_id:   lockedCommunityId || document.getElementById('communityId')?.value || null",
            self.lfg_template,
        )

    def test_community_tabs_do_not_depend_on_alpine_expression_evaluation(self):
        self.assertNotIn('x-data=', self.community_template)
        self.assertNotIn('x-show=', self.community_template)
        self.assertNotIn('@click=', self.community_template)
        self.assertNotIn(':class=', self.community_template)
        for tab in ('overview', 'wall', 'lfg', 'members', 'network'):
            self.assertIn(f'data-community-tab="{tab}"', self.community_template)
            self.assertIn(f'data-community-panel="{tab}"', self.community_template)
        self.assertIn('window.selectCommunityTab = function', self.community_template)

    def test_wall_format_controls_use_touch_safe_click_events(self):
        for action in ('bold', 'italic', 'underline'):
            self.assertIn(
                f'data-csp-click="wallFmt(\'{action}\')"',
                self.community_template,
            )
            self.assertIn(
                f'data-csp-click="replyFmt(\\\'{action}\\\',',
                self.community_template,
            )
        self.assertNotIn('data-csp-mousedown="wallFmt(', self.community_template)
        self.assertNotIn('data-csp-mousedown="replyFmt(', self.community_template)

    def test_wall_picker_triggers_survive_the_outside_click_handler(self):
        for action in ('wallToggleGif()', 'wallToggleEmoji()', 'wallToggleGame()'):
            with self.subTest(action=action):
                self.assertIn(
                    f'data-wall-picker-trigger data-csp-click="{action}"',
                    self.community_template,
                )
        self.assertIn(
            "e.target.closest('[data-wall-picker-trigger]')",
            self.community_template,
        )
        self.assertNotIn(
            "e.target.closest('[onclick*=\"wallToggle\"]')",
            self.community_template,
        )
        self.assertIn(
            'data-prevent-mousedown-default '
            'data-csp-click="wallFmt(\'bold\')"',
            self.community_template,
        )

    def test_integrations_save_across_logical_community(self):
        self.assertIn('siblings = _community_group_rows(db, community)', self.views)
        self.assertIn("(raw_event_discord, event_discord_url, 'event Discord')", self.views)
        self.assertIn("(raw_lfg_discord, lfg_discord_url, 'LFG Discord')", self.views)
        self.assertIn("event_type='lfg_announce'", self.views)

    def test_owner_can_configure_an_unlisted_game_without_a_bot(self):
        self.assertIn('id="lfgSchemaNewGame"', self.community_template)
        self.assertIn('window.startLfgSchemaGame = function()', self.community_template)
        self.assertIn('id="lfgSchemaSearchResults"', self.community_template)
        self.assertIn('/api/igdb/search/?q=', self.community_template)
        self.assertIn('selectLfgSchemaGameResult(game)', self.community_template)
        self.assertIn('game_metadata:', self.community_template)
        self.assertIn('lfgSchemaGameMetadataCard(schema)', self.community_template)
        self.assertIn('A bot is not required to configure any of this.', self.community_template)

    def test_lfg_setup_actions_stay_bound_to_the_visibly_selected_game(self):
        self.assertIn('rebuildLfgSchemaPicker(keepIdentity)', self.community_template)
        self.assertIn('loadLfgSchemas(data.game_key)', self.community_template)
        self.assertIn('activeLfgSchemaMatchesPicker()', self.community_template)
        self.assertIn('Use QuestLog Default for ', self.community_template)
        self.assertIn('schema_id:target.id', self.community_template)
        self.assertIn("'lfg_schema_selection_changed'", self.views)
        self.assertIn("'lfg_schema_version_changed'", self.views)

    def test_community_connections_and_search_are_deduplicated(self):
        self.assertIn('source_ids = [row.id for row in source_rows]', self.views)
        self.assertIn('seen_groups = set()', self.views)
        self.assertIn('excluded_ids = set(_community_group_ids(db, excluded))', self.views)

    def test_wall_supports_four_uploaded_images_and_preserves_legacy_image(self):
        self.assertIn('class WebCommunityPostImage(Base):', self.models)
        self.assertIn('media_urls[:4]', self.views)
        self.assertIn('multiple class="hidden"', self.community_template)
        self.assertIn('wallUploadedImages', self.community_template)
        self.assertIn('CREATE TABLE IF NOT EXISTS web_community_post_images', self.schema_command)

    def test_directory_owner_has_platform_preserving_removal_flow(self):
        self.assertIn('data-show-community-removal', self.communities_template)
        self.assertIn('data-confirm-community-removal', self.communities_template)
        self.assertIn("method: 'DELETE'", self.communities_template)
        self.assertIn(
            'Your platform accounts, servers, bots, and Discord or Fluxer '
            'configuration will stay connected.',
            self.communities_template,
        )

    def test_sidebar_displays_the_primary_platform_of_the_selected_community(self):
        engine = create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        with engine.begin() as db:
            db.execute(text("""
                CREATE TABLE web_communities (
                    id INTEGER PRIMARY KEY, name TEXT, icon_url TEXT, platform TEXT,
                    community_group_id INTEGER, is_primary INTEGER, is_active INTEGER,
                    network_status TEXT
                )
            """))
            db.execute(text("""
                INSERT INTO web_communities VALUES
                    (1, 'Casual Heroes', 'discord.png', 'discord', 7, 0, 1, 'approved'),
                    (2, 'Casual Heroes', 'fluxer.png', 'fluxer', 7, 1, 1, 'approved'),
                    (3, 'Other Community', NULL, 'discord', 9, 1, 1, 'approved'),
                    (4, 'Standalone Community', NULL, 'discord', NULL, 0, 1, 'approved')
            """))
            self.assertEqual(tuple(_sidebar_primary_community(db, 1)),
                             ('Casual Heroes', 'fluxer.png', 'fluxer'))
            self.assertEqual(_sidebar_primary_community(db, 4).name, 'Standalone Community')
            db.execute(text("UPDATE web_communities SET network_status = 'pending' WHERE id = 2"))
            self.assertEqual(_sidebar_primary_community(db, 1).platform, 'discord')
            db.execute(text("UPDATE web_communities SET is_active = 0, network_status = 'approved' WHERE id = 2"))
            self.assertEqual(_sidebar_primary_community(db, 1).platform, 'discord')

    def test_legacy_page_explains_the_community_creation_unlock(self):
        self.assertIn('Create a Community', self.legacy_template)
        self.assertIn('community_creation_access.required', self.legacy_template)
        self.assertIn('community_creation_access.needed', self.legacy_template)

    def test_discord_invite_urls_are_normalized_to_guild_ids(self):
        response = MagicMock()
        response.status_code = 200
        response.json.return_value = {
            'guild': {
                'id': '1524429301460762704',
                'name': '13th Heavy Infantry Division',
                'icon': 'abc123',
            },
            'approximate_member_count': 58,
            'approximate_presence_count': 20,
        }

        resolved = _resolve_discord_invite(
            'https://discord.gg/fHcJdwawQh',
            http_get=MagicMock(return_value=response),
        )

        self.assertEqual(resolved['guild_id'], '1524429301460762704')
        self.assertEqual(resolved['invite_url'], 'https://discord.gg/fHcJdwawQh')
        self.assertEqual(resolved['member_count'], 58)
        self.assertNotIn('discord.gg', resolved['guild_id'])

    def test_discord_invite_parser_rejects_non_discord_and_extra_paths(self):
        self.assertEqual(
            _discord_invite_code('https://discord.com/invite/fHcJdwawQh'),
            'fHcJdwawQh',
        )
        self.assertIsNone(_discord_invite_code('https://example.com/fHcJdwawQh'))
        self.assertIsNone(
            _discord_invite_code('https://discord.gg/fHcJdwawQh/extra')
        )


class CommunityRemovalApiTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.view = api_community_detail
        while hasattr(self.view, '__wrapped__'):
            self.view = self.view.__wrapped__

    def test_owner_removes_all_platform_rows_without_deleting_them(self):
        community = SimpleNamespace(
            id=11,
            owner_id=42,
            is_active=True,
            is_primary=True,
            allow_discovery=True,
            allow_joins=True,
            network_member=True,
            network_status='approved',
            network_approved_at=100,
            network_left_at=None,
            site_xp_to_guild=True,
            updated_at=100,
        )
        sibling = SimpleNamespace(**{**community.__dict__, 'id': 12})
        request = self.factory.delete('/api/communities/11/')
        request.web_user = SimpleNamespace(id=42)

        db = MagicMock()
        community_query = MagicMock()
        user_query = MagicMock()
        db.query.side_effect = lambda model: {
            WebCommunity: community_query,
            WebUser: user_query,
        }[model]
        community_query.filter_by.return_value.first.return_value = community
        context = MagicMock()
        context.__enter__.return_value = db

        with patch(
            'app.questlog_web.views_discovery.get_db_session',
            return_value=context,
        ), patch(
            'app.questlog_web.views_discovery._community_group_rows',
            return_value=[community, sibling],
        ):
            response = self.view(request, 11)

        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        self.assertTrue(payload['platform_connections_preserved'])
        self.assertEqual(payload['removed_ids'], [11, 12])
        for row in (community, sibling):
            self.assertFalse(row.is_active)
            self.assertFalse(row.is_primary)
            self.assertFalse(row.allow_discovery)
            self.assertFalse(row.allow_joins)
            self.assertFalse(row.network_member)
            self.assertFalse(row.site_xp_to_guild)
            self.assertEqual(row.network_status, 'none')
        user_query.filter.return_value.update.assert_called_once_with(
            {'primary_community_id': None},
            synchronize_session=False,
        )
        db.delete.assert_not_called()
        db.commit.assert_called_once()

    def test_non_owner_cannot_remove_community(self):
        community = SimpleNamespace(id=11, owner_id=42, is_active=True)
        request = self.factory.delete('/api/communities/11/')
        request.web_user = SimpleNamespace(id=99)
        db = MagicMock()
        db.query.return_value.filter_by.return_value.first.return_value = community
        context = MagicMock()
        context.__enter__.return_value = db

        with patch(
            'app.questlog_web.views_discovery.get_db_session',
            return_value=context,
        ):
            response = self.view(request, 11)

        self.assertEqual(response.status_code, 403)
        db.commit.assert_not_called()


@override_settings(COMMUNITY_CREATION_MIN_LEGACY=100)
class CommunityCreationAccessTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.view = api_communities
        while hasattr(self.view, '__wrapped__'):
            self.view = self.view.__wrapped__

    @staticmethod
    def user(**overrides):
        values = {
            'id': 42,
            'email_verified': True,
            'legacy_score': 0,
            'is_admin': False,
            'is_mod': False,
        }
        values.update(overrides)
        return SimpleNamespace(**values)

    def test_verified_member_below_threshold_is_locked(self):
        access = community_creation_access(self.user(legacy_score=99))

        self.assertFalse(access['allowed'])
        self.assertEqual(access['required'], 100)
        self.assertEqual(access['needed'], 1)

    def test_threshold_unlocks_creation(self):
        access = community_creation_access(self.user(legacy_score=100))

        self.assertTrue(access['allowed'])
        self.assertEqual(access['needed'], 0)

    def test_unverified_member_stays_locked_even_with_legacy(self):
        access = community_creation_access(
            self.user(email_verified=False, legacy_score=500)
        )

        self.assertFalse(access['allowed'])
        self.assertFalse(access['verified'])

    def test_admin_and_moderator_have_support_bypass(self):
        self.assertTrue(
            community_creation_access(self.user(is_admin=True))['allowed']
        )
        self.assertTrue(
            community_creation_access(self.user(is_mod=True))['allowed']
        )

    def test_api_rejects_low_legacy_before_accepting_payload(self):
        request = self.factory.post(
            '/api/communities/',
            data=json.dumps({'name': 'Too Soon'}),
            content_type='application/json',
        )
        request.web_user = self.user(legacy_score=25)

        response = self.view(request)
        payload = json.loads(response.content)

        self.assertEqual(response.status_code, 403)
        self.assertEqual(payload['code'], 'legacy_required')
        self.assertEqual(payload['legacy_score'], 25)
        self.assertEqual(payload['legacy_required'], 100)
        self.assertEqual(payload['legacy_needed'], 75)

    def test_api_reports_email_verification_separately(self):
        request = self.factory.post(
            '/api/communities/',
            data=json.dumps({'name': 'Unverified'}),
            content_type='application/json',
        )
        request.web_user = self.user(email_verified=False, legacy_score=500)

        response = self.view(request)
        payload = json.loads(response.content)

        self.assertEqual(response.status_code, 403)
        self.assertEqual(payload['code'], 'verify_email')
